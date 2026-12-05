import io
import json
import os
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import status
from fastapi.testclient import TestClient

from app.main import app
from app.routers.auth import get_current_user
from app.services import job_queue_service, media_service
from app.worker import process_single_job


class TestUploadOptimizationAndSeparation(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)
        self.db_path = self.tmp_path / "test_reg.sqlite3"
        media_service.init_recordings_table(db_path=self.db_path)
        job_queue_service.init_jobs_table(db_path=self.db_path)
        self.test_user = {
            "id": "upload-bench-user",
            "name": "Upload Tester",
            "email": "upload@example.com",
            "created_at": 1.0,
        }
        app.dependency_overrides[get_current_user] = lambda: self.test_user
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.tmp_dir.cleanup()

    def test_parallel_out_of_order_chunk_upload_and_zero_copy_chunk0_assembly(self):
        """Concurrent out-of-order chunks assemble byte-for-byte intact and delete temp chunk files."""
        upload_root = self.tmp_path / "uploads"
        payload = b"\x00\x00\x00\x18ftypmp42" + (os.urandom(3 * 1024 * 1024 - 12))  # ~3 MB
        chunk_size = 768 * 1024  # 4 chunks

        with (
            patch.dict(os.environ, {"ECHOTRACE_DATA_DIR": str(self.tmp_path)}),
            patch("app.services.media_service.UPLOAD_DIR", upload_root),
            patch("app.api.media.enqueue_job", return_value={}) as mock_enqueue,
        ):
            media_service.init_recordings_table()
            job_queue_service.init_jobs_table()
            init_resp = self.client.post(
                "/media/upload/init",
                json={"filename": "parallel_video.mp4", "file_size": len(payload), "chunk_size": chunk_size},
            )
            self.assertEqual(init_resp.status_code, status.HTTP_200_OK)
            init_data = init_resp.json()
            upload_id = init_data["upload_id"]
            total_chunks = init_data["total_chunks"]
            self.assertEqual(total_chunks, 4)

            # Upload in reverse + concurrent order to mirror parallel XHR worker pool
            def send_part(idx: int) -> int:
                sl = payload[idx * chunk_size : (idx + 1) * chunk_size]
                resp = self.client.post(
                    "/media/upload/chunk",
                    data={"upload_id": upload_id, "chunk_index": str(idx)},
                    files={"file": (f"part_{idx}", io.BytesIO(sl), "application/octet-stream")},
                )
                return resp.status_code

            with ThreadPoolExecutor(max_workers=3) as pool:
                codes = list(pool.map(send_part, reversed(range(total_chunks))))
            self.assertEqual(codes, [200, 200, 200, 200])

            complete_resp = self.client.post(
                "/media/upload/complete?async_process=true",
                json={"upload_id": upload_id},
            )
            self.assertEqual(complete_resp.status_code, status.HTTP_201_CREATED)
            mock_enqueue.assert_called_once()
            self.assertEqual(mock_enqueue.call_args.kwargs.get("stage"), "upload_completed")

            body = complete_resp.json()
            assembled_file = upload_root / body["saved_filename"]
            self.assertTrue(assembled_file.is_file())
            self.assertEqual(assembled_file.read_bytes(), payload)
            self.assertFalse((upload_root / ".chunks" / upload_id).exists())

            status_resp = self.client.get(f"/media/{body['recording_id']}/status")
            self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(status_resp.json()["processing_stage"], "upload_completed")

    def test_upload_separation_and_core_format_no_conversion(self):
        """Uploading finishes immediately in upload_completed; core formats skip FFmpeg re-encoding; worker emits generating_results."""
        upload_root = self.tmp_path / "uploads_sep"
        mp4_payload = b"\x00\x00\x00\x18ftypmp42" + b"MP4DATA" * 1024

        with (
            patch.dict(os.environ, {"ECHOTRACE_DATA_DIR": str(self.tmp_path)}),
            patch("app.services.media_service.UPLOAD_DIR", upload_root),
        ):
            media_service.init_recordings_table()
            job_queue_service.init_jobs_table()
            # Core MP4/MP3/WAV/M4A must NOT spawn FFmpeg conversion subprocesses
            sample_mp4 = self.tmp_path / "keep_quality.mp4"
            sample_mp4.write_bytes(mp4_payload)
            with patch("subprocess.run") as mock_sub:
                out_path = media_service.normalize_uploaded_media("rec-core-1", sample_mp4)
                mock_sub.assert_not_called()
                self.assertEqual(out_path, sample_mp4.resolve())

            resp = self.client.post(
                "/media/upload?async_process=true",
                files={"file": ("seminar.mp4", io.BytesIO(mp4_payload), "video/mp4")},
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
            rec_id = resp.json()["recording_id"]

            # Job persisted cleanly at upload_completed before worker executes
            job = job_queue_service.get_job(rec_id)
            self.assertIsNotNone(job)
            self.assertEqual(job["stage"], "upload_completed")

            stages_seen = []
            def fake_ingest_recording(**kwargs):
                dc = kwargs.get("detail_callback")
                if dc:
                    dc("extracting_audio", 58, "Extracting audio...")
                    stages_seen.append("extracting_audio")
                    dc("transcribing", 72, "Transcribing...")
                    stages_seen.append("transcribing")
                    dc("generating_results", 90, "Generating results...")
                    stages_seen.append("generating_results")
                return {"status": "success", "duration_seconds": 120.0, "chunk_count": 4}

            claimed = job_queue_service.claim_next_job("test-worker")
            self.assertIsNotNone(claimed)
            with patch("app.api.media.ingest_recording", side_effect=fake_ingest_recording):
                process_single_job(claimed)

            final_job = job_queue_service.get_job(rec_id)
            self.assertEqual(final_job["status"], "completed")
            self.assertEqual(final_job["progress_percent"], 100)
            self.assertEqual(stages_seen, ["extracting_audio", "transcribing", "generating_results"])

    def test_stale_chunk_sessions_pruned_safely(self):
        """Aborted/orphaned chunk upload directories older than max_age_seconds are pruned on new init."""
        upload_root = self.tmp_path / "uploads_prune"
        stale_dir = upload_root / ".chunks" / "stale-session-1"
        stale_dir.mkdir(parents=True, exist_ok=True)
        (stale_dir / "part_000000").write_bytes(b"stale")
        (stale_dir / "session.json").write_text(json.dumps({"created_at": time.time() - 8 * 3600}), encoding="utf-8")

        with patch("app.services.media_service.UPLOAD_DIR", upload_root):
            res = media_service.init_chunked_upload("u1", "fresh.mp4", 1024 * 1024)
            self.assertFalse(stale_dir.exists())
            self.assertTrue((upload_root / ".chunks" / res["upload_id"]).is_dir())


if __name__ == "__main__":
    unittest.main(verbosity=2)
