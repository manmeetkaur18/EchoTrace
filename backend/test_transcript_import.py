import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import chromadb
from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies.auth import get_current_user
from app.main import app
from app.services import media_service, registry_service, transcript_import_service, url_providers


class TestTranscriptImportAndRetryGuards(unittest.TestCase):
    """Covers YouTube/SRT/VTT/JSON transcript import, 3-hour limits, Q&A, and server-block retry guards."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp_path = Path(self.temp_dir.name)
        self.db_path = self.tmp_path / "test_transcript_registry.sqlite3"
        self.chroma_dir = self.tmp_path / "chroma"
        self.chroma_dir.mkdir(parents=True, exist_ok=True)

        registry_service.init_registry(self.db_path)
        media_service.init_recordings_table(self.db_path)
        self.test_user = {
            "id": "usr-transcript-test",
            "name": "Transcript Tester",
            "email": "transcript@example.com",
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

    def test_parse_youtube_copied_srt_vtt_and_duration_boundaries(self):
        """Parses YouTube two-line timestamps, SRT, VTT, and enforces exact 10,800s boundary."""
        yt_copy = """
        0:00
        I dare you to disappear for two months.
        0:12
        Eliminate distractions and track every week.
        1:02:15
        Here is the 90-day reflection.
        """
        parsed_yt = transcript_import_service.parse_imported_transcript(yt_copy)
        segs = parsed_yt["segments"]
        self.assertEqual(len(segs), 3)
        self.assertEqual(segs[0]["start"], 0.0)
        self.assertEqual(segs[0]["end"], 12.0)
        self.assertEqual(segs[2]["start"], 3735.0)

        srt_sample = """1
00:00:01,500 --> 00:00:05,250
<i>Welcome</i> to EchoTrace.

2
00:00:06,000 --> 00:00:10,000
Second line of caption.
"""
        parsed_srt = transcript_import_service.parse_imported_transcript(srt_sample, filename="notes.srt")
        self.assertEqual(len(parsed_srt["segments"]), 2)
        self.assertEqual(parsed_srt["segments"][0]["text"], "Welcome to EchoTrace.")
        self.assertEqual(parsed_srt["segments"][0]["start"], 1.5)

        vtt_sample = """WEBVTT

00:10.000 --> 00:14.500
<c>First VTT caption</c>
"""
        parsed_vtt = transcript_import_service.parse_imported_transcript(vtt_sample, filename="captions.vtt")
        self.assertEqual(parsed_vtt["segments"][0]["start"], 10.0)
        self.assertEqual(parsed_vtt["segments"][0]["end"], 14.5)

        # Boundary: exact 3 hours (3:00:00 == 10,800s) allowed
        exact_3h = "[0:00] Start\n[3:00:00] Wrap up right at three hours."
        parsed_3h = transcript_import_service.parse_imported_transcript(exact_3h, duration_hint_seconds=10800.0)
        self.assertEqual(parsed_3h["segments"][-1]["end"], 10800.0)

        # Exceeding 3 hours (3:00:05 > 10,800s) rejected cleanly
        over_3h = "[0:00] Start\n[3:00:05] Beyond limit."
        with self.assertRaises(ValueError) as exc:
            transcript_import_service.parse_imported_transcript(over_3h)
        self.assertIn("3 hours", str(exc.exception))

    def test_post_transcript_endpoint_indexes_chromadb_and_powers_rag(self):
        """POST /media/transcript creates transcript recording linked to YouTube URL and supports RAG Q&A."""
        chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
        test_col = chroma_client.get_or_create_collection(
            name="echotrace_transcript_e2e",
            metadata={"hnsw:space": "cosine"},
        )
        fake_vec = [0.05] * 768

        with (
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=_s_dz1Y_sAg"),
            patch(
                "app.services.url_providers.fetch_official_youtube_metadata",
                return_value=url_providers.SourceMetadata(
                    url="https://www.youtube.com/watch?v=_s_dz1Y_sAg",
                    provider="youtube_oembed",
                    platform="youtube",
                    availability="supported",
                    title="I DARE YOU TO DISAPPEAR FOR 2 MONTHS! (Watch before 2027)",
                    uploader="Raj Shamani Insights",
                    thumbnail_url="https://i.ytimg.com/vi/_s_dz1Y_sAg/hqdefault.jpg",
                ),
            ),
            patch("app.services.pipeline_service.embed_document", return_value=fake_vec),
            patch("app.services.vector_store_service.get_vector_collection", return_value=test_col),
            patch("app.services.retrieval_service.get_vector_collection", return_value=test_col),
            patch("app.services.retrieval_service.embed_query", return_value=fake_vec),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
        ):
            resp = self.client.post(
                "/media/transcript?async_process=false",
                data={
                    "source_url": "https://www.youtube.com/watch?v=_s_dz1Y_sAg",
                    "transcript_text": "0:00\nFocus deeply for two months.\n0:18\nBuild lasting habits.",
                },
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED, msg=resp.text)
            payload = resp.json()
            rec_id = payload["recording_id"]
            self.assertEqual(payload["job_id"], rec_id)
            self.assertEqual(payload["media_type"], "transcript")

            st_resp = self.client.get(f"/media/{rec_id}/status")
            self.assertEqual(st_resp.status_code, status.HTTP_200_OK)
            st_data = st_resp.json()
            self.assertEqual(st_data["status"], "ready")
            self.assertEqual(st_data["original_filename"], "I DARE YOU TO DISAPPEAR FOR 2 MONTHS! (Watch before 2027)")
            self.assertEqual(st_data["platform"], "youtube")
            self.assertGreater(st_data["chunk_count"], 0)

            # Also verify uploading an .srt file directly via POST /media/transcript
            srt_bytes = b"1\n00:00:00,000 --> 00:00:05,000\nUploaded subtitle test.\n"
            srt_resp = self.client.post(
                "/media/transcript?async_process=false",
                data={"title": "Subtitle Upload Demo"},
                files={"file": ("captions.srt", srt_bytes, "text/plain")},
            )
            self.assertEqual(srt_resp.status_code, status.HTTP_201_CREATED, msg=srt_resp.text)
            srt_id = srt_resp.json()["recording_id"]
            srt_status = self.client.get(f"/media/{srt_id}/status").json()
            self.assertEqual(srt_status["status"], "ready")
            self.assertEqual(srt_status["original_filename"], "Subtitle Upload Demo")

            mock_groq = MagicMock()
            mock_choice = MagicMock()
            mock_choice.message.content = json.dumps({
                "answer": "The speaker recommends focusing deeply for two months.",
                "used_source_indices": [1],
                "abstain": False,
            })
            mock_groq.chat.completions.create.return_value.choices = [mock_choice]
            with patch("app.services.rag_service.get_groq_client", return_value=mock_groq):
                rag_resp = self.client.post(
                    "/api/rag/ask",
                    json={"query": "What does the speaker recommend?", "recording_id": rec_id, "top_k": 5},
                )
                self.assertEqual(rag_resp.status_code, status.HTTP_200_OK)
                self.assertTrue(rag_resp.json()["has_evidence"])

                # Global search (recording_id=None) also finds imported transcript chunks
                with patch("app.routers.rag.list_recordings_meta", side_effect=lambda **kw: media_service.list_recordings_meta(**kw, db_path=self.db_path)):
                    global_resp = self.client.post(
                        "/api/rag/ask",
                        json={"query": "What does the speaker recommend?", "top_k": 5},
                    )
                self.assertEqual(global_resp.status_code, status.HTTP_200_OK)
                self.assertTrue(global_resp.json()["has_evidence"])

            # Verify GET /media/{rec_id}/transcript returns indexed chunks
            tr_resp = self.client.get(f"/media/{rec_id}/transcript")
            self.assertEqual(tr_resp.status_code, status.HTTP_200_OK)
            self.assertGreater(tr_resp.json()["chunk_count"], 0)

    def test_parse_bom_vtt_styles_and_rolling_caption_dedup(self):
        """Handles UTF-8 BOM, multi-line VTT STYLE/NOTE blocks, and rolling caption line overlap."""
        bom_vtt = (
            "\ufeffWEBVTT\n\n"
            "STYLE\n::cue {\n  color: white;\n}\n\n"
            "NOTE Generated captions\nline two of note\n\n"
            "00:00:01.000 --> 00:00:03.000 align:start position:0%\n"
            "First sentence starts\ncontinues here.\n\n"
            "00:00:03.000 --> 00:00:05.500\n"
            "continues here.\nSecond sentence begins.\n"
        )
        parsed = transcript_import_service.parse_imported_transcript(bom_vtt, filename="rolling.vtt")
        segs = parsed["segments"]
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0]["text"], "First sentence starts continues here.")
        self.assertEqual(segs[1]["text"], "Second sentence begins.")

    def test_attach_transcript_to_blocked_youtube_recording_and_enforce_ownership(self):
        """Attaching a transcript via recording_id upgrades a failed YouTube recording in place and isolates users."""
        chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
        test_col = chroma_client.get_or_create_collection(
            name="echotrace_transcript_attach",
            metadata={"hnsw:space": "cosine"},
        )
        fake_vec = [0.07] * 768

        blocked_id = "11111111-2222-4333-8444-555555555555"
        other_user_rec = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"

        media_service.upsert_recording_meta(
            recording_id=blocked_id,
            original_filename="You Can Change Your Emotional Patterns In 30 Days",
            saved_filename=f"{blocked_id}.mp4",
            media_type="video",
            status="failed",
            processing_stage="failed",
            error_message="YouTube blocked server access from this cloud host. Your EchoTrace account is active — use Import Transcript or upload the video file directly.",
            source_url="https://www.youtube.com/watch?v=i7l_wSgTOP0",
            thumbnail_url="https://i.ytimg.com/vi/i7l_wSgTOP0/hqdefault.jpg",
            platform="youtube",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )
        media_service.upsert_recording_meta(
            recording_id=other_user_rec,
            original_filename="Other User Video",
            saved_filename=f"{other_user_rec}.mp4",
            media_type="video",
            status="failed",
            owner_user_id="usr-someone-else",
            db_path=self.db_path,
        )

        with (
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=i7l_wSgTOP0"),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=None),
            patch("app.services.pipeline_service.embed_document", return_value=fake_vec),
            patch("app.services.vector_store_service.get_vector_collection", return_value=test_col),
            patch("app.services.retrieval_service.get_vector_collection", return_value=test_col),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
        ):
            # Cross-user recording_id attachment must be rejected (403)
            forbidden = self.client.post(
                "/media/transcript?async_process=false",
                data={
                    "recording_id": other_user_rec,
                    "transcript_text": "0:00\nUnauthorized attempt.",
                },
            )
            self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

            # Owner attaching VTT transcript upgrades the exact same recording_id
            vtt_bytes = b"WEBVTT\n\n00:00.000 --> 00:08.000\nEmotional patterns can shift in 30 days.\n"
            upgrade = self.client.post(
                "/media/transcript?async_process=false",
                data={"recording_id": blocked_id},
                files={"file": ("patterns.vtt", vtt_bytes, "text/vtt")},
            )
            self.assertEqual(upgrade.status_code, status.HTTP_201_CREATED, msg=upgrade.text)
            self.assertEqual(upgrade.json()["recording_id"], blocked_id)

            upgraded_meta = self.client.get(f"/media/{blocked_id}/status").json()
            self.assertEqual(upgraded_meta["status"], "ready")
            self.assertEqual(upgraded_meta["media_type"], "transcript")
            self.assertIsNone(upgraded_meta["error_message"])
            self.assertEqual(upgraded_meta["original_filename"], "You Can Change Your Emotional Patterns In 30 Days")
            self.assertEqual(upgraded_meta["thumbnail_url"], "https://i.ytimg.com/vi/i7l_wSgTOP0/hqdefault.jpg")
            self.assertEqual(upgraded_meta["source_url"], "https://www.youtube.com/watch?v=i7l_wSgTOP0")

            tr_resp = self.client.get(f"/media/{blocked_id}/transcript")
            self.assertEqual(tr_resp.status_code, status.HTTP_200_OK)
            self.assertIn("Emotional patterns can shift in 30 days.", tr_resp.json()["chunks"][0]["text"])

            # Verify POST /api/rag/search finds exact phrase & returns timestamped section
            with (
                patch("app.routers.rag.list_recordings_meta", side_effect=lambda **kw: media_service.list_recordings_meta(**kw, db_path=self.db_path)),
                patch("app.routers.rag.get_recording_transcript_chunks", side_effect=lambda rid: media_service.get_recording_transcript_chunks(rid, db_path=self.db_path, collection=test_col)),
                patch("app.routers.rag.search_transcript_chunks", return_value=[]),
            ):
                srch = self.client.post(
                    "/api/rag/search",
                    json={"query": "shift in 30 days", "top_k": 5},
                )
                self.assertEqual(srch.status_code, status.HTTP_200_OK, msg=srch.text)
                srch_data = srch.json()
                self.assertEqual(srch_data["total"], 1)
                self.assertEqual(srch_data["results"][0]["recording_id"], blocked_id)
                self.assertEqual(srch_data["results"][0]["match_type"], "phrase")

    def test_reject_empty_and_malformed_transcripts_and_auto_associate_failed_url(self):
        """Rejects empty/malformed SRT, VTT, JSON, binary, and symbol-only inputs; auto-upgrades failed URL records."""
        invalid_samples = [
            ("", "empty.txt"),
            ("   \n  ", "blank.txt"),
            ("WEBVTT\n\n", "empty.vtt"),
            ("1\n00:00:01 --> invalid_end\nbad cue\n", "bad_cue.srt"),
            ("1\n00:99:99,000 --> 00:00:05,000\nout of range seconds\n", "bad_time.srt"),
            ("{invalid json", "broken.json"),
            ("hello\x00world", "binary.txt"),
            ("--- ??? !!!", "symbols.txt"),
        ]
        for text, fname in invalid_samples:
            with self.subTest(fname=fname):
                with self.assertRaises(ValueError):
                    transcript_import_service.parse_imported_transcript(text, filename=fname)

        # Auto-associating a failed YouTube recording by matching source_url
        chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
        test_col = chroma_client.get_or_create_collection(
            name="echotrace_auto_attach",
            metadata={"hnsw:space": "cosine"},
        )
        fake_vec = [0.09] * 768
        failed_id = "22222222-3333-4444-8555-666666666666"
        media_service.upsert_recording_meta(
            recording_id=failed_id,
            original_filename="How To Attract Money, Love & Career?",
            saved_filename=f"{failed_id}.mp4",
            media_type="video",
            status="failed",
            processing_stage="failed",
            error_message="YouTube blocked server access from this cloud host.",
            source_url="https://www.youtube.com/watch?v=v9AHBtbk-E0",
            thumbnail_url="https://i.ytimg.com/vi/v9AHBtbk-E0/hqdefault.jpg",
            platform="youtube",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )
        with (
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=v9AHBtbk-E0"),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=None),
            patch("app.services.pipeline_service.embed_document", return_value=fake_vec),
            patch("app.services.vector_store_service.get_vector_collection", return_value=test_col),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.api.media.find_recording_by_source_url", side_effect=lambda *a, **kw: media_service.find_recording_by_source_url(*a, **kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
        ):
            resp = self.client.post(
                "/media/transcript?async_process=false",
                data={
                    "source_url": "https://www.youtube.com/watch?v=v9AHBtbk-E0",
                    "transcript_text": "0:00\nClarity and visualization shape daily action.",
                },
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED, msg=resp.text)
            self.assertEqual(resp.json()["recording_id"], failed_id)

    def test_retry_blocked_youtube_recording_returns_409_and_flags_non_retryable(self):
        """Server-blocked YouTube recordings report retryable=False and reject repeated retry calls cleanly."""
        media_service.upsert_recording_meta(
            recording_id="rec-yt-blocked-1",
            original_filename="Blocked YouTube Video",
            saved_filename="rec-yt-blocked-1.mp4",
            media_type="video",
            status="failed",
            error_message="YouTube blocked server access from this cloud host. Your EchoTrace account is active — use Import Transcript or upload the video file directly.",
            source_url="https://www.youtube.com/watch?v=_s_dz1Y_sAg",
            platform="youtube",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with (
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
        ):
            st_resp = self.client.get("/media/rec-yt-blocked-1/status")
            self.assertEqual(st_resp.status_code, status.HTTP_200_OK)
            self.assertFalse(st_resp.json()["retryable"])

            retry_resp = self.client.post("/media/rec-yt-blocked-1/retry")
            self.assertEqual(retry_resp.status_code, status.HTTP_409_CONFLICT)
            self.assertIn("Import Transcript", retry_resp.json()["detail"])

    def test_waiting_for_transcript_auto_upgrades_on_srt_import(self):
        """A waiting_for_transcript YouTube recording upgrades cleanly in place when a transcript is imported."""
        chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
        test_col = chroma_client.get_or_create_collection(
            name="echotrace_wait_upgrade",
            metadata={"hnsw:space": "cosine"},
        )
        fake_vec = [0.05] * 768
        waiting_id = "33333333-4444-4555-8666-777777777777"
        media_service.upsert_recording_meta(
            recording_id=waiting_id,
            original_filename="Waiting YouTube Workspace",
            saved_filename=f"{waiting_id}.youtube",
            media_type="youtube",
            status="waiting_for_transcript",
            processing_stage="waiting_for_transcript",
            error_message="YouTube restricts automated access from this server.",
            source_url="https://www.youtube.com/watch?v=v9AHBtbk-E0",
            thumbnail_url="https://i.ytimg.com/vi/v9AHBtbk-E0/hqdefault.jpg",
            platform="youtube",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        srt_bytes = b"1\n00:00:00,000 --> 00:00:06,000\nMindset shifts compound daily.\n"
        with (
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=v9AHBtbk-E0"),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=None),
            patch("app.services.pipeline_service.embed_document", return_value=fake_vec),
            patch("app.services.vector_store_service.get_vector_collection", return_value=test_col),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.api.media.find_recording_by_source_url", side_effect=lambda *a, **kw: media_service.find_recording_by_source_url(*a, **kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
        ):
            resp = self.client.post(
                "/media/transcript?async_process=false",
                data={"source_url": "https://www.youtube.com/watch?v=v9AHBtbk-E0"},
                files={"file": ("mindset.srt", srt_bytes, "application/x-subrip")},
            )
            self.assertEqual(resp.status_code, status.HTTP_201_CREATED, msg=resp.text)
            self.assertEqual(resp.json()["recording_id"], waiting_id)

            status_meta = self.client.get(f"/media/{waiting_id}/status").json()
            self.assertEqual(status_meta["status"], "ready")
            self.assertEqual(status_meta["media_type"], "transcript")
            self.assertEqual(status_meta["platform"], "youtube")
            self.assertIsNone(status_meta["error_message"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
