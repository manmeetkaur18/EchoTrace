import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import status
from fastapi.testclient import TestClient

from app import worker
from app.dependencies.auth import get_current_user
from app.main import app
from app.services import job_queue_service, media_service, registry_service, url_providers


class TestPersistentJobQueueAndResumability(unittest.TestCase):
    """Covers SQLite persistent job queue, HTTP 202 async dispatch, worker recovery, and resumable yt-dlp."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp_path = Path(self.temp_dir.name)
        self.db_path = self.tmp_path / "test_jobs.sqlite3"
        self.upload_dir = self.tmp_path / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        registry_service.init_registry(self.db_path)
        media_service.init_recordings_table(self.db_path)
        job_queue_service.init_jobs_table(self.db_path)
        self.test_user = {
            "id": "usr-worker-test",
            "name": "Worker Tester",
            "email": "worker@example.com",
            "created_at": 100.0,
        }
        app.dependency_overrides[get_current_user] = lambda: self.test_user
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_persistent_job_queue_enqueue_claim_progress_and_restart_recovery(self):
        """Jobs persist cleanly in SQLite, renew leases, and recover on server restart without resetting to fail."""
        job_queue_service.enqueue_job(
            recording_id="rec-job-1",
            job_type="url_ingest",
            payload={"url": "https://www.youtube.com/watch?v=i7l_wSgTOP0"},
            user_id=self.test_user["id"],
            max_attempts=2,
            db_path=self.db_path,
        )
        claimed = job_queue_service.claim_next_job("worker-a", lease_seconds=60.0, db_path=self.db_path)
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed["status"], "running")
        self.assertEqual(claimed["attempts"], 1)

        # Update progress mid-download
        job_queue_service.update_job_progress(
            "rec-job-1",
            stage="downloading",
            progress_percent=42,
            stage_detail="Downloading media: 42% (58.6 / 139.5 MB)",
            db_path=self.db_path,
        )
        cur = job_queue_service.get_job("rec-job-1", db_path=self.db_path)
        self.assertEqual(cur["progress_percent"], 42)
        self.assertIn("42%", cur["stage_detail"])

        # Simulate restart interrupting a running job -> recovered back to queued cleanly
        recovered = job_queue_service.requeue_interrupted_jobs(db_path=self.db_path)
        self.assertEqual(recovered, 1)
        reclaimed = job_queue_service.claim_next_job("worker-b", db_path=self.db_path)
        self.assertEqual(reclaimed["attempts"], 2)

        job_queue_service.complete_job("rec-job-1", db_path=self.db_path)
        done = job_queue_service.get_job("rec-job-1", db_path=self.db_path)
        self.assertEqual(done["status"], "completed")
        self.assertEqual(done["progress_percent"], 100)

    def test_long_video_audio_preference_and_resumable_part_retention(self):
        """
        Long >45m YouTube videos (like i7l_wSgTOP0 at 9040s) prefer compact M4A audio, preserve .part
        staging files on transient timeout/drop for --continue resume, and clean up after completion.
        """
        staging_root = self.tmp_path / "data"
        meta_9040 = url_providers.SourceMetadata(
            url="https://www.youtube.com/watch?v=i7l_wSgTOP0",
            provider="yt_dlp",
            platform="youtube",
            availability="supported",
            title="Long Talk 2.5h",
            duration_seconds=9040.0,
            raw_info={"id": "i7l_wSgTOP0"},
        )

        class FakeProc:
            def __init__(self, lines, returncode=0):
                self.stdout = iter(lines)
                self.returncode = returncode
            def poll(self):
                return self.returncode
            def kill(self):
                pass
            def wait(self, timeout=5):
                return self.returncode

        captured_cmds = []
        progress_updates = []

        with (
            patch.object(url_providers, "resolve_data_dir", return_value=staging_root),
            patch("app.services.url_ingestion_service.get_upload_dir", return_value=self.upload_dir),
            patch.object(url_providers.YtDlpProvider, "fetch_metadata", return_value=meta_9040),
        ):
            def fake_popen(cmd, **kw):
                captured_cmds.append(cmd)
                out_idx = cmd.index("-o") + 1
                tpl = cmd[out_idx]
                if len(captured_cmds) == 1:
                    # First attempt writes partial .part file then fails transiently
                    part_file = Path(tpl.replace("%(ext)s", "m4a") + ".part")
                    part_file.parent.mkdir(parents=True, exist_ok=True)
                    part_file.write_bytes(b"partial-audio-data")
                    return FakeProc(["ERROR: HTTP Error 503: Service Unavailable\n"], returncode=1)
                # Second attempt sees preserved .part file and completes cleanly
                final_m4a = Path(tpl.replace("%(ext)s", "m4a"))
                final_m4a.write_bytes(b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 128)
                return FakeProc([
                    "ET_PROG|69750000|139500000|139500000| 50.0%\n",
                    "ET_PROG|139500000|139500000|139500000|100.0%\n",
                ], returncode=0)

            provider = url_providers.YtDlpProvider()
            with patch("subprocess.Popen", side_effect=fake_popen):
                # Attempt 1 fails transiently -> must keep .part file in staging dir
                with self.assertRaises(url_providers.TemporarilyUnavailableError) as err1:
                    provider.download(
                        "https://youtu.be/i7l_wSgTOP0",
                        recording_id="rec-resume-1",
                        detail_callback=lambda st, pct, msg: progress_updates.append((st, pct, msg)),
                    )
                self.assertTrue(err1.exception.retryable)
                staging_dir = url_providers.get_ytdlp_staging_dir("rec-resume-1")
                self.assertTrue((staging_dir / "rec-resume-1.m4a.part").is_file())

                # Validate compact audio format preference + resumable flags
                fmt_flag = captured_cmds[0][captured_cmds[0].index("-f") + 1]
                self.assertTrue(fmt_flag.startswith("ba[ext=m4a]"))
                self.assertIn("--continue", captured_cmds[0])
                self.assertIn("--socket-timeout", captured_cmds[0])

                # Attempt 2 resumes & completes -> final file moved to uploads/ and staging dir cleaned up
                res = provider.download(
                    "https://youtu.be/i7l_wSgTOP0",
                    recording_id="rec-resume-1",
                    detail_callback=lambda st, pct, msg: progress_updates.append((st, pct, msg)),
                )
                self.assertEqual(res.media_type, "audio")
                self.assertEqual(res.extension, ".m4a")
                self.assertTrue((self.upload_dir / "rec-resume-1.m4a").is_file())
                self.assertFalse(staging_dir.exists())
                self.assertTrue(any(p[0] == "downloading" and p[1] >= 35 for p in progress_updates))

    def test_async_url_endpoint_and_worker_end_to_end(self):
        """POST /media/url returns HTTP 202 with job_id immediately, then worker advances status to ready."""
        with (
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=i7l_wSgTOP0"),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=None),
            patch("app.api.media.find_recording_by_source_url", return_value=None),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
        ):
            resp = self.client.post("/media/url", json={"url": "https://youtu.be/i7l_wSgTOP0"})
            self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED, msg=resp.text)
            pdata = resp.json()
            job_id = pdata["job_id"]
            self.assertEqual(pdata["processing_stage"], "url_validated")

            claimed = job_queue_service.claim_next_job("test-worker", db_path=self.db_path)
            self.assertEqual(claimed["job_id"], job_id)

            media_file = self.upload_dir / f"{job_id}.m4a"
            media_file.write_bytes(b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 64)
            with (
                patch("app.api.media.run_url_ingestion_background") as mock_bg,
                patch("app.services.url_providers.resolve_data_dir", return_value=self.tmp_path / "data"),
            ):
                worker.process_single_job(claimed)
                mock_bg.assert_called_once_with(
                    url="https://www.youtube.com/watch?v=i7l_wSgTOP0",
                    recording_id=job_id,
                    requested_episode=None,
                    raise_on_error=True,
                )

            done_job = job_queue_service.get_job(job_id, db_path=self.db_path)
            self.assertEqual(done_job["status"], "completed")
            self.assertEqual(done_job["progress_percent"], 100)

    def test_embed_documents_batches_and_reports_progress(self):
        """embed_documents shares one Gemini client, batches chunks, and invokes progress callback."""
        from app.services import embedding_service

        mock_client = MagicMock()
        def fake_embed(model, contents, config):
            resp = MagicMock()
            resp.embeddings = [MagicMock(values=[0.02] * 768) for _ in contents]
            return resp

        mock_client.models.embed_content.side_effect = fake_embed
        prog = []
        vectors = embedding_service.embed_documents(
            [f"Chunk {i}" for i in range(120)],
            batch_size=50,
            client=mock_client,
            progress_callback=lambda d, t: prog.append((d, t)),
        )
        self.assertEqual(len(vectors), 120)
        self.assertEqual(len(vectors[0]), 768)
        self.assertEqual(mock_client.models.embed_content.call_count, 3)  # 50 + 50 + 20
        self.assertEqual(prog, [(50, 120), (100, 120), (120, 120)])

    def test_embed_documents_retries_on_rate_limit_429(self):
        """embed_documents honors 429 retryDelay, emits status updates, and completes."""
        from app.services import embedding_service

        mock_client = MagicMock()
        calls = {"count": 0}

        def fake_embed(model, contents, config):
            calls["count"] += 1
            if calls["count"] == 2:
                raise RuntimeError(
                    "429 RESOURCE_EXHAUSTED: Free Tier limit exceeded. Please retry in 7.5s."
                )
            resp = MagicMock()
            resp.embeddings = [MagicMock(values=[0.03] * 768) for _ in contents]
            return resp

        mock_client.models.embed_content.side_effect = fake_embed
        statuses = []
        with patch("app.services.embedding_service.time.sleep") as mock_sleep:
            vectors = embedding_service.embed_documents(
                [f"Chunk {i}" for i in range(60)],
                batch_size=50,
                client=mock_client,
                status_callback=lambda d, t, msg: statuses.append((d, t, msg)),
            )

        self.assertEqual(len(vectors), 60)
        self.assertEqual(calls["count"], 3)
        mock_sleep.assert_called_once_with(10.0)  # 7.5s + 2.5s safety margin
        self.assertTrue(any("waiting ~10s" in s[2] for s in statuses))

    def test_embed_documents_fails_fast_on_daily_quota_429(self):
        """Daily Free Tier 429 (retryDelay > 120s / PerDay) fails fast instead of looping 8x90s."""
        from app.services import embedding_service

        mock_client = MagicMock()
        mock_client.models.embed_content.side_effect = RuntimeError(
            "429 RESOURCE_EXHAUSTED: EmbedContentRequestsPerDayPerUserPerProjectPerModel-FreeTier "
            "exceeded. Please retry in 9h14m15s. 'retryDelay': '33255s'"
        )
        with patch("app.services.embedding_service.time.sleep") as mock_sleep:
            with self.assertRaises(RuntimeError) as ctx:
                embedding_service.embed_documents(["Chunk 0"], batch_size=50, client=mock_client)

        self.assertIn("daily quota exceeded", str(ctx.exception).lower())
        mock_sleep.assert_not_called()
        self.assertEqual(mock_client.models.embed_content.call_count, 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
