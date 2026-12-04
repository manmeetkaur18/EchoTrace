import io
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

# Ensure 'backend' directory is in Python search path
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies.auth import get_current_user
from app.main import app
from app.services import media_service
from app.services.registry_service import init_registry


class TestMediaAPI(unittest.TestCase):
    """
    Tests for media upload, streaming with HTTP Range requests,
    metadata tracking, status reporting, and transcript retrieval.
    """

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.temp_dir.name)
        self.db_path = self.tmp_path / "test_registry.sqlite3"
        init_registry(db_path=self.db_path)
        media_service.init_recordings_table(db_path=self.db_path)
        self.test_user = {
            "id": "usr-media-test",
            "name": "Media Tester",
            "email": "media@example.com",
            "created_at": 100.0,
        }
        app.dependency_overrides[get_current_user] = lambda: self.test_user

    def tearDown(self):
        app.dependency_overrides.clear()
        self.temp_dir.cleanup()

    # -----------------------------------------------------------------------
    # 1. Media Streaming & HTTP Range Requests
    # -----------------------------------------------------------------------
    def test_stream_media_returns_200_and_accept_ranges(self):
        """Streaming endpoint returns 200 OK with Accept-Ranges: bytes when no Range header is sent."""
        dummy_file = self.tmp_path / "test-rec-1.mp3"
        dummy_content = b"EchoTraceAudioByteStreamContent12345"
        dummy_file.write_bytes(dummy_content)
        media_service.upsert_recording_meta(
            recording_id="test-rec-1",
            original_filename="test-rec-1.mp3",
            media_type="audio",
            status="ready",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with (
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.get_media_file_path", return_value=dummy_file),
        ):
            response = self.client.get("/media/stream/test-rec-1")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.headers.get("accept-ranges"), "bytes")
        self.assertIn("audio/mpeg", response.headers.get("content-type", ""))
        self.assertEqual(response.content, dummy_content)

    def test_stream_media_supports_http_range_requests(self):
        """Streaming endpoint returns 206 Partial Content when Range header is provided."""
        dummy_file = self.tmp_path / "test-rec-seek.mp4"
        dummy_content = b"0123456789abcdefghijklmnopqrstuvwxyz"
        dummy_file.write_bytes(dummy_content)
        media_service.upsert_recording_meta(
            recording_id="test-rec-seek",
            original_filename="test-rec-seek.mp4",
            media_type="video",
            status="ready",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with (
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.get_media_file_path", return_value=dummy_file),
        ):
            response = self.client.get(
                "/media/stream/test-rec-seek",
                headers={"Range": "bytes=0-9"},
            )

        self.assertEqual(response.status_code, status.HTTP_206_PARTIAL_CONTENT)
        self.assertEqual(response.headers.get("content-range"), f"bytes 0-9/{len(dummy_content)}")
        self.assertEqual(response.content, b"0123456789")

    def test_stream_media_not_found(self):
        """Streaming non-existent recording returns 404."""
        with (
            patch("app.dependencies.auth.get_recording_meta", return_value=None),
            patch("app.api.media.get_media_file_path", return_value=None),
        ):
            response = self.client.get("/media/stream/nonexistent-id-123")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_stream_media_invalid_id_rejected(self):
        """Path traversal or invalid characters in recording_id return 400 Bad Request."""
        response = self.client.get("/media/stream/../../etc/passwd")
        # FastAPI router will either match 404 or our handler 400
        self.assertIn(response.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND))

    # -----------------------------------------------------------------------
    # 2. Media Upload & Ingestion Integration
    # -----------------------------------------------------------------------
    @patch("app.api.media.ingest_recording")
    def test_upload_media_triggers_ingestion(self, mock_ingest):
        """POST /media/upload saves file and triggers ingestion."""
        mock_ingest.return_value = {
            "status": "success",
            "recording_id": "test-rec-up",
            "duration_seconds": 45.5,
            "chunk_count": 3,
        }

        audio_bytes = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 200
        file_payload = ("test_speech.mp3", io.BytesIO(audio_bytes), "audio/mpeg")

        response = self.client.post(
            "/media/upload?async_process=false",
            files={"file": file_payload},
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        data = response.json()
        self.assertTrue(data["success"])
        self.assertIn("recording_id", data)
        self.assertEqual(data["original_filename"], "test_speech.mp3")
        self.assertEqual(data["media_type"], "audio")
        mock_ingest.assert_called_once()

    # -----------------------------------------------------------------------
    # 3. Status and Transcript Retrieval
    # -----------------------------------------------------------------------
    def test_get_recording_status(self):
        """GET /media/{recording_id}/status returns recording metadata."""
        rec_id = "test-status-rec-1"
        media_service.upsert_recording_meta(
            recording_id=rec_id,
            original_filename="lecture.mp4",
            saved_filename=f"{rec_id}.mp4",
            media_type="video",
            file_size=10240,
            status="ready",
            duration_seconds=120.0,
            chunk_count=5,
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)):
            response = self.client.get(f"/media/{rec_id}/status")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["recording_id"], rec_id)
        self.assertEqual(data["status"], "ready")
        self.assertEqual(data["duration_seconds"], 120.0)
        self.assertEqual(data["chunk_count"], 5)

    def test_get_recording_status_not_found(self):
        """GET /media/{recording_id}/status for non-existent recording returns 404."""
        with patch("app.dependencies.auth.get_recording_meta", return_value=None):
            response = self.client.get("/media/definitely-not-found-999/status")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_get_recording_transcript(self):
        """GET /media/{recording_id}/transcript returns timestamped chunks."""
        rec_id = "test-transcript-rec"
        media_service.upsert_recording_meta(
            recording_id=rec_id,
            original_filename="speech.mp3",
            media_type="audio",
            status="ready",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )
        mock_chunks = [
            {
                "chunk_id": f"{rec_id}_000000",
                "recording_id": rec_id,
                "chunk_index": 0,
                "start": 0.0,
                "end": 10.5,
                "timestamp_range": "00:00–00:10",
                "text": "First chunk of transcribed speech.",
                "segment_count": 1,
            },
            {
                "chunk_id": f"{rec_id}_000001",
                "recording_id": rec_id,
                "chunk_index": 1,
                "start": 10.5,
                "end": 22.0,
                "timestamp_range": "00:10–00:22",
                "text": "Second chunk of transcribed speech.",
                "segment_count": 1,
            },
        ]

        with (
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.get_recording_transcript_chunks", return_value=mock_chunks),
        ):
            response = self.client.get(f"/media/{rec_id}/transcript")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["recording_id"], rec_id)
        self.assertEqual(data["chunk_count"], 2)
        self.assertEqual(len(data["chunks"]), 2)
        self.assertEqual(data["chunks"][0]["start"], 0.0)
        self.assertEqual(data["chunks"][0]["timestamp_range"], "00:00–00:10")

    def test_list_recordings(self):
        """GET /media/recordings returns array of user's owned recordings."""
        media_service.upsert_recording_meta(
            recording_id="rec-list-1",
            original_filename="a.mp3",
            saved_filename="rec-list-1.mp3",
            media_type="audio",
            file_size=1000,
            status="ready",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )
        media_service.upsert_recording_meta(
            recording_id="rec-list-2",
            original_filename="b.mp4",
            saved_filename="rec-list-2.mp4",
            media_type="video",
            file_size=2000,
            status="processing",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with patch("app.api.media.list_recordings_meta", side_effect=lambda **kw: media_service.list_recordings_meta(**kw, db_path=self.db_path)):
            response = self.client.get("/media/recordings")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 2)
        rec_ids = [r["recording_id"] for r in data]
        self.assertIn("rec-list-1", rec_ids)
        self.assertIn("rec-list-2", rec_ids)

    # -----------------------------------------------------------------------
    # 4. CORS Support
    # -----------------------------------------------------------------------
    def test_cors_headers_present(self):
        """Cross-origin requests from localhost:5173 receive CORS allow headers."""
        response = self.client.options(
            "/media/upload",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertIn(response.status_code, (status.HTTP_200_OK, status.HTTP_204_NO_CONTENT))
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://localhost:5173")

    def test_cors_127_0_0_1_allowed(self):
        """Cross-origin requests from 127.0.0.1:5173 receive CORS allow headers."""
        response = self.client.options(
            "/media/upload",
            headers={
                "Origin": "http://127.0.0.1:5173",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertIn(response.status_code, (status.HTTP_200_OK, status.HTTP_204_NO_CONTENT))
        self.assertEqual(response.headers.get("access-control-allow-origin"), "http://127.0.0.1:5173")

    def test_cors_unauthorized_origin_rejected(self):
        """Unauthorized origins do not receive CORS allow header."""
        response = self.client.options(
            "/media/upload",
            headers={
                "Origin": "http://malicious-site.org",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertNotEqual(response.headers.get("access-control-allow-origin"), "http://malicious-site.org")

    # -----------------------------------------------------------------------
    # 5. Error Sanitization Tests
    # -----------------------------------------------------------------------
    def test_sanitize_error_message_api_keys(self):
        """API keys are redacted from error messages."""
        raw = "Groq service error with key gsk_abc123secretToken456 and sk-secretKey789"
        sanitized = media_service.sanitize_error_message(raw)
        self.assertNotIn("gsk_abc123secretToken456", sanitized)
        self.assertNotIn("sk-secretKey789", sanitized)

    def test_sanitize_error_message_passwords_and_internals(self):
        """Database connection strings and passwords are redacted."""
        raw = "Exception: CRITICAL: DATABASE_PASSWORD=secret_db_pass_123 failed on internal-db:5432"
        sanitized = media_service.sanitize_error_message(raw)
        self.assertNotIn("secret_db_pass_123", sanitized)
        self.assertNotIn("internal-db", sanitized)
        self.assertIn("unexpected server error", sanitized.lower())

    def test_sanitize_error_message_filesystem_paths(self):
        """Local filesystem paths are not leaked to clients."""
        raw = "FileNotFoundError: D:\\EchoTrace\\backend\\data\\uploads\\private_user_file.mp4 does not exist"
        sanitized = media_service.sanitize_error_message(raw)
        self.assertNotIn("D:\\EchoTrace", sanitized)
        self.assertNotIn("private_user_file", sanitized)

    def test_sanitize_error_message_actionable_categories(self):
        """Actionable diagnostic categories are preserved in friendly format."""
        yt_msg = "Direct downloading or unauthorized scraping of YouTube video 'dQw4w9WgXcQ' is restricted."
        self.assertIn("YouTube downloading is restricted", media_service.sanitize_error_message(yt_msg))

        size_msg = "Download exceeded maximum allowed limit of 100 MB (read 105.20 MB)."
        self.assertIn("exceeds the maximum allowed", media_service.sanitize_error_message(size_msg))

        empty_msg = "Downloaded file is empty (0 bytes)."
        self.assertIn("empty (0 bytes)", media_service.sanitize_error_message(empty_msg))

        fmt_msg = "Downloaded content signature is invalid, unrecognized, or untrusted."
        self.assertIn("unsupported or corrupted", media_service.sanitize_error_message(fmt_msg))

        seg_msg = "Audio extraction failed: FFmpeg segment 2 extraction failed with exit code 1"
        self.assertIn("Audio extraction or segmentation failed", media_service.sanitize_error_message(seg_msg))

    def test_ingestion_failure_stores_sanitized_error(self):
        """Ingestion failure stores a sanitized error in recordings_meta."""
        with patch("app.api.media.ingest_recording", side_effect=RuntimeError("Groq key gsk_superSecret999 failed on C:\\secret\\file.wav")):
            with patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)):
                from app.api.media import run_ingestion_background
                run_ingestion_background("rec-err-test", self.tmp_path / "dummy.mp3")

        meta = media_service.get_recording_meta("rec-err-test", db_path=self.db_path)
        self.assertEqual(meta["status"], "failed")
        self.assertNotIn("gsk_superSecret999", meta["error_message"])
        self.assertNotIn("C:\\secret", meta["error_message"])
        self.assertIn("Speech transcription failed", meta["error_message"])

    # -----------------------------------------------------------------------
    # 6. URL Ingestion Media Type Distinction
    # -----------------------------------------------------------------------
    def test_url_ingestion_mp4_sets_video_media_type(self):
        """MP4 URL ingestion records media_type as 'video'."""
        dummy_mp4 = self.tmp_path / "rec-url-vid.mp4"
        dummy_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100)

        with patch("app.services.url_ingestion_service.ingest_from_url", return_value={"status": "success", "media_type": "video", "duration_seconds": 12.0, "chunk_count": 2}):
            with patch("app.api.media.get_media_file_path", return_value=dummy_mp4):
                with patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)):
                    from app.api.media import run_url_ingestion_background
                    run_url_ingestion_background("https://example.com/recording.mp4", "rec-url-vid")

        meta = media_service.get_recording_meta("rec-url-vid", db_path=self.db_path)
        self.assertEqual(meta["status"], "ready")
        self.assertEqual(meta["media_type"], "video")

    def test_url_ingestion_audio_sets_audio_media_type(self):
        """MP3 URL ingestion records media_type as 'audio'."""
        dummy_mp3 = self.tmp_path / "rec-url-aud.mp3"
        dummy_mp3.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 100)

        with patch("app.services.url_ingestion_service.ingest_from_url", return_value={"status": "success", "media_type": "audio", "duration_seconds": 25.0, "chunk_count": 3}):
            with patch("app.api.media.get_media_file_path", return_value=dummy_mp3):
                with patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)):
                    from app.api.media import run_url_ingestion_background
                    run_url_ingestion_background("https://example.com/podcast.mp3", "rec-url-aud")

        meta = media_service.get_recording_meta("rec-url-aud", db_path=self.db_path)
        self.assertEqual(meta["status"], "ready")
        self.assertEqual(meta["media_type"], "audio")

    # -----------------------------------------------------------------------
    # 7. BackgroundTasks Injection & Synchronous Ingestion Execution
    # -----------------------------------------------------------------------
    def test_background_tasks_dependency_injection(self):
        """FastAPI route signatures inject BackgroundTasks without default instances."""
        import inspect
        from app.api.media import upload_media, ingest_url_endpoint

        for fn in (upload_media, ingest_url_endpoint):
            sig = inspect.signature(fn)
            bg_param = sig.parameters.get("background_tasks")
            self.assertIsNotNone(bg_param)
            # Default should be empty (dependency injection), not a pre-instantiated BackgroundTasks()
            self.assertEqual(bg_param.default, inspect.Parameter.empty)

    @patch("app.api.media.run_in_threadpool")
    @patch("app.api.media.save_uploaded_media")
    def test_upload_media_sync_uses_threadpool(self, mock_save, mock_threadpool):
        """When async_process=False, ingestion runs in threadpool to prevent blocking the event loop."""
        mock_save.return_value = {
            "saved_filename": "sync-test.mp3",
            "original_filename": "sync-test.mp3",
            "file_size": 500,
            "media_type": "audio",
            "file_path": str(self.tmp_path / "sync-test.mp3"),
        }
        mock_threadpool.return_value = None

        audio_bytes = b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 100
        file_payload = ("sync-test.mp3", io.BytesIO(audio_bytes), "audio/mpeg")

        with patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)):
            with patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)):
                response = self.client.post(
                    "/media/upload?async_process=false",
                    files={"file": file_payload},
                )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        mock_threadpool.assert_called_once()

    # -----------------------------------------------------------------------
    # 8. Recording Deletion (DELETE /media/{recording_id})
    # -----------------------------------------------------------------------
    def test_delete_failed_recording_success(self):
        """DELETE /media/{recording_id} removes failed recording metadata and files."""
        # 1. Seed failed recording metadata owned by test user
        media_service.upsert_recording_meta(
            recording_id="rec-del-fail-1",
            original_filename="https://youtu.be/bad123",
            saved_filename="rec-del-fail-1.media",
            media_type="audio",
            file_size=0,
            status="failed",
            error_message="YouTube downloading is restricted.",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        # 2. Seed a mock media file in temporary uploads dir
        media_file = self.tmp_path / "rec-del-fail-1.mp3"
        media_file.write_bytes(b"dummy")

        with patch("app.services.media_service.UPLOAD_DIR", self.tmp_path):
            with patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)):
                with patch("app.api.media.delete_recording_data", side_effect=lambda rid: media_service.delete_recording_data(rid, db_path=self.db_path)):
                    response = self.client.delete("/media/rec-del-fail-1")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertTrue(data.get("success"))

        # Verify metadata is removed from SQLite
        self.assertIsNone(media_service.get_recording_meta("rec-del-fail-1", db_path=self.db_path))

    def test_delete_processing_recording_returns_409_conflict(self):
        """Attempting to delete an actively processing recording returns 409 Conflict."""
        media_service.upsert_recording_meta(
            recording_id="rec-del-proc",
            original_filename="processing_lecture.mp4",
            status="processing",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)):
            response = self.client.delete("/media/rec-del-proc")

        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT)
        self.assertIn("actively processing", response.json().get("detail", ""))

    def test_delete_nonexistent_recording_returns_404(self):
        """Deleting a non-existent recording returns 404 Not Found."""
        with patch("app.dependencies.auth.get_recording_meta", return_value=None):
            response = self.client.delete("/media/rec-does-not-exist")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_delete_invalid_recording_id_returns_400(self):
        """Path traversal or invalid characters in recording_id return 400 Bad Request."""
        response = self.client.delete("/media/../../etc/passwd")
        self.assertIn(response.status_code, (status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND))

    def test_delete_cleans_chromadb_vectors_safely(self):
        """ChromaDB vectors matching recording_id are deleted while others remain untouched."""
        mock_collection = MagicMock()
        mock_collection.get.return_value = {"ids": ["rec-target_v_1_000000", "rec-target_v_1_000001"]}

        media_service.upsert_recording_meta(
            recording_id="rec-target",
            original_filename="target.mp4",
            status="ready",
            db_path=self.db_path,
        )

        result = media_service.delete_recording_data(
            "rec-target",
            db_path=self.db_path,
            collection=mock_collection,
        )

        self.assertTrue(result["success"])
        mock_collection.delete.assert_called_once_with(ids=["rec-target_v_1_000000", "rec-target_v_1_000001"])

    def test_delete_leaves_other_recordings_intact(self):
        """Deleting recording A does not touch recording B's metadata."""
        media_service.upsert_recording_meta(
            recording_id="rec-keep",
            original_filename="keep_me.mp4",
            status="ready",
            db_path=self.db_path,
        )
        media_service.upsert_recording_meta(
            recording_id="rec-delete",
            original_filename="delete_me.mp4",
            status="failed",
            db_path=self.db_path,
        )

        media_service.delete_recording_data("rec-delete", db_path=self.db_path)

        # Confirm rec-delete is gone
        self.assertIsNone(media_service.get_recording_meta("rec-delete", db_path=self.db_path))
        # Confirm rec-keep is still present and intact
        keep_meta = media_service.get_recording_meta("rec-keep", db_path=self.db_path)
        self.assertIsNotNone(keep_meta)
        self.assertEqual(keep_meta["original_filename"], "keep_me.mp4")

    # -----------------------------------------------------------------------
    # 9. Configurable Upload Limit, Multi-Format Normalization & Stream Tokens
    # -----------------------------------------------------------------------
    def test_upload_supports_additional_video_formats_and_normalizes(self):
        """Uploads of .mov/.mkv/.webm save with media_type='video', bind owner, and normalize to .mp4."""
        import os
        import subprocess

        with patch("app.api.media.ingest_recording") as mock_ingest:
            mock_ingest.return_value = {
                "status": "success",
                "recording_id": "norm-test",
                "duration_seconds": 2.0,
                "chunk_count": 1,
            }

            mov_path = self.tmp_path / "clip.mov"
            ffmpeg_res = subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=160x120:r=5:d=2",
                    "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono",
                    "-t", "2",
                    "-c:v", "libx264", "-c:a", "aac",
                    "-f", "mov", str(mov_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(ffmpeg_res.returncode, 0, msg=ffmpeg_res.stderr)
            mov_bytes = mov_path.read_bytes()

            with (
                patch("app.services.media_service.UPLOAD_DIR", self.tmp_path / "uploads"),
                patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
                patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
                patch.dict(os.environ, {}, clear=False),
            ):
                response = self.client.post(
                    "/media/upload?async_process=false",
                    files={"file": ("sample_screen.mov", io.BytesIO(mov_bytes), "video/quicktime")},
                )

            self.assertEqual(response.status_code, status.HTTP_201_CREATED, msg=response.text)
            payload = response.json()
            self.assertEqual(payload["media_type"], "video")
            self.assertTrue(payload.get("stream_token"))

            rec_id = payload["recording_id"]
            meta = media_service.get_recording_meta(rec_id, db_path=self.db_path)
            self.assertEqual(meta["owner_user_id"], self.test_user["id"])
            self.assertEqual(meta["status"], "ready")
            self.assertEqual(meta["saved_filename"], f"{rec_id}.mp4")
            self.assertTrue((self.tmp_path / "uploads" / f"{rec_id}.mp4").is_file())
            self.assertFalse((self.tmp_path / "uploads" / f"{rec_id}.mov").exists())

        # Invalid extension still returns 400
        bad_resp = self.client.post(
            "/media/upload?async_process=false",
            files={"file": ("notes.txt", io.BytesIO(b"hello"), "text/plain")},
        )
        self.assertEqual(bad_resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_upload_configurable_size_limit_and_413_cleanup(self):
        """Upload size limit respects MAX_UPLOAD_SIZE_MB and cleans partial file on 413."""
        import os

        with patch.dict(os.environ, {"MAX_UPLOAD_SIZE_MB": "512"}, clear=False):
            self.assertEqual(media_service.get_max_upload_size_mb(), 512)
            self.assertEqual(media_service.get_max_upload_size_bytes(), 512 * 1024 * 1024)

        upload_dir = self.tmp_path / "uploads_limit"
        with (
            patch("app.services.media_service.UPLOAD_DIR", upload_dir),
            patch("app.services.media_service.MAX_FILE_SIZE_BYTES", 1024),  # 1 KB limit for test
        ):
            too_big = b"\x00" * 2048
            resp = self.client.post(
                "/media/upload?async_process=false",
                files={"file": ("too_big.mp4", io.BytesIO(too_big), "video/mp4")},
            )
            self.assertEqual(resp.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
            self.assertEqual(list(upload_dir.glob("*")), [])

    def test_long_duration_local_video_audio_extraction_and_segmentation(self):
        """A 37-minute synthetic video extracts audio and segments cleanly without duration caps."""
        import subprocess
        from app.services import audio_service, pipeline_service

        long_mp4 = self.tmp_path / "long_37min.mp4"
        ffmpeg_res = subprocess.run(
            [
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=64x64:r=1:d=2220",
                "-f", "lavfi", "-i", "anullsrc=r=8000:cl=mono",
                "-t", "2220",
                "-c:v", "libx264", "-tune", "stillimage", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "16k",
                str(long_mp4),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        self.assertEqual(ffmpeg_res.returncode, 0, msg=ffmpeg_res.stderr)

        duration = audio_service.get_media_duration(long_mp4)
        self.assertGreaterEqual(duration, 2219.0)

        with (
            patch("app.services.audio_service.PROCESSED_DIR", self.tmp_path / "processed"),
            patch("app.services.pipeline_service.chunk_transcript", return_value=[{"chunk_index": 0, "start": 0.0, "end": 5.0, "text": "Long test", "segment_count": 1}]),
            patch("app.services.pipeline_service.embed_document", return_value=[0.1, 0.2, 0.3]),
            patch("app.services.pipeline_service.store_transcript_chunks", return_value={"recording_id": "rec-long-37m", "stored_count": 1, "ids": ["rec-long-37m_0"]}),
            patch("app.services.pipeline_service.transcribe_segmented_audio", return_value={"text": "Long test", "segments": [{"id": 0, "start": 0.0, "end": 5.0, "text": "Long test"}], "language": "en"}) as mock_seg_transcribe,
        ):
            outcome = pipeline_service.ingest_recording("rec-long-37m", long_mp4)

        self.assertGreaterEqual(outcome["duration_seconds"], 2219.0)
        # 2220s @ 16kHz mono PCM WAV (~71 MB > 25 MB limit) must trigger 4 segments
        self.assertTrue(mock_seg_transcribe.called)
        seg_paths = mock_seg_transcribe.call_args[0][0]
        self.assertEqual(len(seg_paths), 4)

    def test_stream_token_authorizes_media_stream_without_cookies(self):
        """Scoped stream_token allows <video>/<audio> streaming when third-party cookies are absent."""
        from app.services import auth_service

        media_file = self.tmp_path / "rec-stream-tok.mp4"
        media_bytes = b"\x00\x00\x00\x18ftypmp42EchoTraceVideoStream"
        media_file.write_bytes(media_bytes)

        media_service.upsert_recording_meta(
            recording_id="rec-stream-tok",
            original_filename="clip.mp4",
            saved_filename="rec-stream-tok.mp4",
            media_type="video",
            file_size=len(media_bytes),
            status="ready",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        # Clear dependency override so real token/cookie auth runs against test DB
        saved_override = app.dependency_overrides.pop(get_current_user, None)
        try:
            with (
                patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
                patch("app.services.auth_service._STREAM_SIGNING_SECRET_CACHE", None),
                patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
                patch("app.api.media.get_media_file_path", return_value=media_file),
            ):
                token = auth_service.create_stream_token(
                    self.test_user["id"],
                    "rec-stream-tok",
                )

                unauth = self.client.get("/media/stream/rec-stream-tok")
                self.assertEqual(unauth.status_code, status.HTTP_401_UNAUTHORIZED)

                bad_tok = self.client.get("/media/stream/rec-stream-tok?st=invalid.sig")
                self.assertEqual(bad_tok.status_code, status.HTTP_401_UNAUTHORIZED)

                ok = self.client.get(f"/media/stream/rec-stream-tok?st={token}")
                self.assertEqual(ok.status_code, status.HTTP_200_OK)
                self.assertEqual(ok.content, media_bytes)
        finally:
            if saved_override is not None:
                app.dependency_overrides[get_current_user] = saved_override

    def test_health_and_public_overview_report_upload_capabilities(self):
        """/health and /api/public/overview expose safe configuration status without secrets."""
        health = self.client.get("/health")
        self.assertEqual(health.status_code, status.HTTP_200_OK)
        h_data = health.json()
        self.assertEqual(h_data["status"], "healthy")
        self.assertIn("environment", h_data)
        self.assertIn("cors_configured", h_data)
        self.assertGreaterEqual(h_data["max_upload_size_mb"], 1)

        overview = self.client.get("/api/public/overview")
        self.assertEqual(overview.status_code, status.HTTP_200_OK)
        caps = overview.json()["public_capabilities"]
        self.assertIn("MOV", caps["supported_formats"])
        self.assertGreaterEqual(caps["max_upload_size_mb"], 1)

    def test_health_unaffected_by_legacy_opentelemetry_logger_provider(self):
        """Disabling FastAPI native telemetry prevents 500 crashes when opentelemetry._logs uses legacy 1-arg get_logger."""
        import opentelemetry._logs as otel_logs

        class DummyLoggerProvider:
            pass

        def legacy_one_arg_get_logger(name):
            return name

        with (
            patch.object(otel_logs, "get_logger_provider", return_value=DummyLoggerProvider()),
            patch.object(otel_logs, "get_logger", side_effect=legacy_one_arg_get_logger),
        ):
            resp = self.client.get("/health")

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.json()["status"], "healthy")
        self.assertIn("ffmpeg_available", resp.json())

    def test_chunked_upload_init_chunks_complete_and_cleanup(self):
        """Chunked upload accepts multi-part chunks, enforces ownership, assembles file cleanly, and removes temp chunks."""
        upload_root = self.tmp_path / "chunk_uploads"
        payload_bytes = b"\x00\x00\x00\x18ftypmp42" + (b"ABCDEFGH12345678" * 40000)  # ~640 KB
        chunk_size = 262144  # 256 KB -> 3 chunks

        with (
            patch("app.services.media_service.UPLOAD_DIR", upload_root),
            patch("app.api.media.ingest_recording", return_value={"status": "success", "duration_seconds": 10.0, "chunk_count": 1}),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
        ):
            init_resp = self.client.post(
                "/media/upload/init",
                json={
                    "filename": "lecture_37min.mp4",
                    "file_size": len(payload_bytes),
                    "chunk_size": chunk_size,
                },
            )
            self.assertEqual(init_resp.status_code, status.HTTP_200_OK, msg=init_resp.text)
            init_data = init_resp.json()
            upload_id = init_data["upload_id"]
            self.assertEqual(init_data["total_chunks"], 3)

            # Different user must receive 403 Forbidden
            saved_override = app.dependency_overrides[get_current_user]
            try:
                app.dependency_overrides[get_current_user] = lambda: {"id": "other-user", "name": "Other", "email": "o@x.com", "created_at": 1.0}
                forbidden = self.client.post(
                    "/media/upload/chunk",
                    data={"upload_id": upload_id, "chunk_index": "0"},
                    files={"file": ("part0", io.BytesIO(payload_bytes[:chunk_size]), "application/octet-stream")},
                )
                self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)
            finally:
                app.dependency_overrides[get_current_user] = saved_override

            # Upload all 3 chunks as rightful owner
            for idx in range(3):
                chunk_slice = payload_bytes[idx * chunk_size : (idx + 1) * chunk_size]
                c_resp = self.client.post(
                    "/media/upload/chunk",
                    data={"upload_id": upload_id, "chunk_index": str(idx)},
                    files={"file": (f"part{idx}", io.BytesIO(chunk_slice), "application/octet-stream")},
                )
                self.assertEqual(c_resp.status_code, status.HTTP_200_OK, msg=c_resp.text)

            done_resp = self.client.post(
                "/media/upload/complete?async_process=false",
                json={"upload_id": upload_id},
            )
            self.assertEqual(done_resp.status_code, status.HTTP_201_CREATED, msg=done_resp.text)
            done_data = done_resp.json()
            rec_id = done_data["recording_id"]

            assembled = upload_root / done_data["saved_filename"]
            self.assertTrue(assembled.is_file())
            self.assertEqual(assembled.read_bytes(), payload_bytes)
            self.assertFalse((upload_root / ".chunks" / upload_id).exists())

            meta = media_service.get_recording_meta(rec_id, db_path=self.db_path)
            self.assertEqual(meta["owner_user_id"], self.test_user["id"])
            self.assertEqual(meta["media_type"], "video")
            self.assertEqual(meta["status"], "ready")

            # Abort cleanup endpoint works too
            init2 = self.client.post(
                "/media/upload/init",
                json={"filename": "cancel_me.mp4", "file_size": chunk_size, "chunk_size": chunk_size},
            ).json()
            del_resp = self.client.delete(f"/media/upload/{init2['upload_id']}")
            self.assertEqual(del_resp.status_code, status.HTTP_200_OK)
            self.assertFalse((upload_root / ".chunks" / init2["upload_id"]).exists())

    def test_audio_duration_falls_back_to_ffmpeg_when_ffprobe_missing(self):
        """When system ffprobe raises FileNotFoundError, get_media_duration falls back to ffmpeg -i parsing."""
        import subprocess
        from app.services import audio_service

        sample_file = self.tmp_path / "dummy_37min.mp4"
        sample_file.write_bytes(b"\x00" * 512)

        def fake_run(cmd, **kwargs):
            if cmd[0] == "ffprobe":
                raise FileNotFoundError("ffprobe not installed")
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=1,
                stdout="",
                stderr="Input #0, mov,mp4...\n  Duration: 00:37:00.50, start: 0.000000, bitrate: 800 kb/s",
            )

        with patch("subprocess.run", side_effect=fake_run):
            dur = audio_service.get_media_duration(sample_file)

        self.assertAlmostEqual(dur, 2220.5, places=2)


if __name__ == "__main__":
    unittest.main()
