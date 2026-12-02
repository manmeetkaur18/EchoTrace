import json
from pathlib import Path
import shutil
import subprocess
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
from app.services import media_service, registry_service, url_ingestion_service, url_providers
from app.services.url_providers import (
    AVAILABILITY_ACCESS_RESTRICTED,
    AVAILABILITY_SUPPORTED,
    AVAILABILITY_TEMPORARILY_UNAVAILABLE,
    AVAILABILITY_UNSUPPORTED,
    AccessRestrictedError,
    DirectMediaProvider,
    DownloadFailedError,
    PodcastProvider,
    TemporarilyUnavailableError,
    UnsupportedSourceError,
    URLSourceResolver,
    YtDlpProvider,
    normalize_downloaded_media,
)


class TestExtendedURLProvidersAndFormats(unittest.TestCase):
    """Covers WebM/OGG/FLAC direct URLs, yt-dlp metadata/download, restrictions, and normalization."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.upload_dir = Path(self.temp_dir.name)
        self.patch_upload = patch.object(url_ingestion_service, "UPLOAD_DIR", self.upload_dir)
        self.patch_upload.start()

    def tearDown(self):
        self.patch_upload.stop()
        try:
            self.temp_dir.cleanup()
        except Exception:
            pass

    def test_detect_webm_ogg_flac_magic_bytes(self):
        """Magic byte detection supports WebM (EBML), OGG, and FLAC containers."""
        self.assertEqual(url_ingestion_service.detect_extension_from_magic_bytes(b"\x1a\x45\xdf\xa3\x9f"), ".webm")
        self.assertEqual(url_ingestion_service.detect_extension_from_magic_bytes(b"OggS\x00\x02"), ".ogg")
        self.assertEqual(url_ingestion_service.detect_extension_from_magic_bytes(b"fLaC\x00\x00"), ".flac")

    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("httpx.Client.get")
    @patch("app.services.url_providers.normalize_downloaded_media")
    @patch("app.services.url_ingestion_service.ingest_recording")
    def test_direct_webm_url_downloads_and_normalizes(self, mock_ingest, mock_norm, mock_get, mock_val):
        """Direct WebM URL streams cleanly, normalizes to MP4, and enters ingest_recording."""
        mock_resp = MagicMock()
        mock_resp.is_redirect = False
        mock_resp.status_code = 200
        mock_resp.headers = {"Content-Type": "video/webm", "Content-Length": "120"}
        mock_resp.iter_bytes.return_value = [b"\x1a\x45\xdf\xa3" + b"\x00" * 116]
        mock_get.return_value = mock_resp

        norm_mp4 = self.upload_dir / "rec-webm-1.mp4"
        norm_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 50)
        mock_norm.return_value = (norm_mp4, ".mp4", "video")
        mock_ingest.return_value = {"status": "success", "duration_seconds": 12.0, "chunk_count": 2}

        stages = []
        result = url_ingestion_service.ingest_from_url(
            "https://cdn.example.com/clip.webm",
            recording_id="rec-webm-1",
            progress_callback=stages.append,
        )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["media_type"], "video")
        self.assertIn("validating_url", stages)
        self.assertIn("downloading_media", stages)
        mock_ingest.assert_called_once()

    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("subprocess.run")
    def test_youtube_metadata_preview_resolution(self, mock_run, mock_val):
        """Supported YouTube URL resolves title, thumbnail, duration, and media_type via yt-dlp."""
        info_payload = {
            "id": "dQw4w9WgXcQ",
            "title": "Public Lecture on AI",
            "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
            "duration": 212.5,
            "vcodec": "avc1",
            "acodec": "mp4a",
            "is_live": False,
            "extractor_key": "Youtube",
            "url": "https://rr1---sn.googlevideo.com/videoplayback",
        }
        mock_run.return_value = MagicMock(returncode=0, stdout=json.dumps(info_payload), stderr="")

        resolver = URLSourceResolver()
        preview = resolver.inspect_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ").to_preview_dict()

        self.assertTrue(preview["supported"])
        self.assertEqual(preview["availability"], AVAILABILITY_SUPPORTED)
        self.assertEqual(preview["platform"], "youtube")
        self.assertEqual(preview["title"], "Public Lecture on AI")
        self.assertEqual(preview["duration_seconds"], 212.5)
        self.assertEqual(preview["media_type"], "video")

        # Security check: ensure shell=False and safe flags are always used
        _, kwargs = mock_run.call_args
        self.assertFalse(kwargs.get("shell"))
        cmd = mock_run.call_args[0][0]
        self.assertIn("--no-playlist", cmd)
        self.assertIn("--no-exec", cmd)
        self.assertIn("--no-cookies-from-browser", cmd)

    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("subprocess.run")
    def test_ytdlp_successful_download_and_ingestion(self, mock_run, mock_val):
        """Permitted yt-dlp download saves normalized MP4 and passes into ingest_recording."""
        info_payload = {
            "id": "abc123xyz99",
            "title": "Permitted Video",
            "thumbnail": "https://example.com/thumb.jpg",
            "duration": 45.0,
            "vcodec": "avc1",
            "acodec": "mp4a",
            "is_live": False,
            "extractor_key": "Youtube",
        }

        def fake_subprocess(cmd, **kwargs):
            if "--dump-single-json" in cmd:
                return MagicMock(returncode=0, stdout=json.dumps(info_payload), stderr="")
            # Simulate yt-dlp writing file to -o template path
            out_idx = cmd.index("-o") + 1
            out_path = Path(cmd[out_idx].replace("%(ext)s", "mp4"))
            out_path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100)
            return MagicMock(returncode=0, stdout="", stderr="")

        mock_run.side_effect = fake_subprocess

        with patch("app.services.url_ingestion_service.ingest_recording") as mock_ingest:
            mock_ingest.return_value = {"status": "success", "duration_seconds": 45.0, "chunk_count": 2}
            result = url_ingestion_service.ingest_from_url(
                "https://www.youtube.com/watch?v=abc123xyz99",
                recording_id="rec-yt-ok",
            )

        self.assertEqual(result["status"], "success")
        self.assertEqual(result["title"], "Permitted Video")
        self.assertEqual(result["platform"], "youtube")
        self.assertTrue((self.upload_dir / "rec-yt-ok.mp4").is_file())

    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("subprocess.run")
    def test_private_drm_and_unsupported_sources_classified(self, mock_run, mock_val):
        """Private, DRM, rate-limited, and unsupported URLs map to exact availability classifications."""
        resolver = URLSourceResolver()

        cases = [
            ("ERROR: Private video. Sign in if you've been granted access", AVAILABILITY_ACCESS_RESTRICTED),
            ("ERROR: This video is DRM protected", AVAILABILITY_ACCESS_RESTRICTED),
            ("ERROR: HTTP Error 429: Too Many Requests", AVAILABILITY_TEMPORARILY_UNAVAILABLE),
            ("ERROR: Unsupported URL: https://example.com/article", AVAILABILITY_UNSUPPORTED),
        ]
        for stderr_msg, expected_avail in cases:
            with self.subTest(stderr_msg=stderr_msg):
                mock_run.return_value = MagicMock(returncode=1, stdout="", stderr=stderr_msg)
                meta = resolver.inspect_url("https://www.youtube.com/watch?v=restricted1")
                self.assertFalse(meta.availability == AVAILABILITY_SUPPORTED)
                self.assertEqual(meta.availability, expected_avail)

    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("subprocess.run")
    def test_excessive_duration_and_live_stream_rejected(self, mock_run, mock_val):
        """Excessive duration (>2h) and live streams are safely rejected before download."""
        provider = YtDlpProvider()

        # Live stream
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"id": "live1", "title": "24/7 Live", "is_live": True}),
            stderr="",
        )
        with self.assertRaises(AccessRestrictedError):
            provider.fetch_metadata("https://www.youtube.com/watch?v=live1")

        # Duration > 7200s
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"id": "long1", "title": "10h Stream", "duration": 36000, "is_live": False}),
            stderr="",
        )
        with self.assertRaises(url_providers.URLSourceError) as ctx:
            provider.fetch_metadata("https://www.youtube.com/watch?v=long1")
        self.assertIn("maximum allowed limit", str(ctx.exception))

    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("subprocess.run")
    def test_download_timeout_raises_temporarily_unavailable(self, mock_run, mock_val):
        """yt-dlp subprocess timeout raises TemporarilyUnavailableError cleanly."""
        info_payload = {"id": "slow1", "title": "Slow Video", "duration": 30, "is_live": False}
        mock_run.side_effect = [
            MagicMock(returncode=0, stdout=json.dumps(info_payload), stderr=""),
            subprocess.TimeoutExpired(cmd=["yt-dlp"], timeout=180),
        ]
        provider = YtDlpProvider()
        with self.assertRaises(TemporarilyUnavailableError):
            provider.download("https://www.youtube.com/watch?v=slow1", recording_id="rec-timeout")

    @patch("app.services.url_ingestion_service.validate_url_security")
    @patch("subprocess.run")
    def test_ssrf_in_extracted_stream_url_blocked(self, mock_run, mock_val):
        """SSRF inside yt-dlp extracted media URLs is caught by _validate_extracted_urls."""
        def val_side(u):
            if "127.0.0.1" in u:
                raise ValueError("Access denied: private IP 127.0.0.1")
            return u

        mock_val.side_effect = val_side
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({
                "id": "ssrf1",
                "title": "Rebound Stream",
                "duration": 10,
                "url": "http://127.0.0.1:8080/internal_secret.mp4",
            }),
            stderr="",
        )
        provider = YtDlpProvider()
        with self.assertRaises(ValueError) as ctx:
            provider.fetch_metadata("https://public-site.example/video")
        self.assertIn("Access denied", str(ctx.exception))

    @patch("app.services.url_providers._probe_has_video_stream", return_value=True)
    @patch("subprocess.run")
    def test_ffmpeg_normalization_failure_cleans_up(self, mock_run, mock_probe):
        """FFmpeg failure during .webm normalization raises DownloadFailedError without lingering output."""
        src_webm = self.upload_dir / "bad_clip.webm"
        src_webm.write_bytes(b"\x1a\x45\xdf\xa3" + b"\x00" * 100)
        mock_run.return_value = MagicMock(returncode=1, stdout="", stderr="Invalid data found")

        with self.assertRaises(DownloadFailedError):
            normalize_downloaded_media(src_webm, recording_id="rec-ff-fail", target_dir=self.upload_dir)
        self.assertFalse((self.upload_dir / "rec-ff-fail.mp4").exists())


class TestURLAPIIntegrationAndEndToEndRAG(unittest.TestCase):
    """Tests /media/url/preview, /media/url deduplication, /retry, playback Range, and RAG timestamps."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.tmp_path = Path(self.temp_dir.name)
        self.db_path = self.tmp_path / "test_registry.sqlite3"
        self.upload_dir = self.tmp_path / "uploads"
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self.chroma_dir = self.tmp_path / "chroma"
        self.chroma_dir.mkdir(parents=True, exist_ok=True)

        registry_service.init_registry(self.db_path)
        media_service.init_recordings_table(self.db_path)
        self.test_user = {
            "id": "usr-url-test",
            "name": "URL Tester",
            "email": "url@example.com",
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

    def test_url_preview_endpoint_returns_metadata(self):
        """POST /media/url/preview returns source availability and metadata preview."""
        mock_preview = {
            "url": "https://www.youtube.com/watch?v=demo1234567",
            "supported": True,
            "availability": "supported",
            "provider": "yt_dlp",
            "platform": "youtube",
            "title": "EchoTrace Architecture Demo",
            "thumbnail_url": "https://i.ytimg.com/vi/demo1234567/hqdefault.jpg",
            "duration_seconds": 180.0,
            "media_type": "video",
            "is_live": False,
            "reason": None,
        }
        with patch("app.services.url_ingestion_service.inspect_url_source", return_value=mock_preview):
            resp = self.client.post("/media/url/preview", json={"url": "https://www.youtube.com/watch?v=demo1234567"})

        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.json()
        self.assertTrue(data["supported"])
        self.assertEqual(data["title"], "EchoTrace Architecture Demo")
        self.assertEqual(data["platform"], "youtube")

    def test_duplicate_url_ingestion_is_deduplicated(self):
        """Submitting an identical active/ready URL returns the existing recording_id without re-downloading."""
        media_service.upsert_recording_meta(
            recording_id="rec-existing-1",
            original_filename="Existing Video",
            saved_filename="rec-existing-1.mp4",
            media_type="video",
            status="ready",
            source_url="https://example.com/lecture.mp4",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u):
            with patch("app.api.media.find_recording_by_source_url", side_effect=lambda url, **kw: media_service.find_recording_by_source_url(url, **kw, db_path=self.db_path)):
                resp = self.client.post("/media/url", json={"url": "https://example.com/lecture.mp4"})

        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(data["recording_id"], "rec-existing-1")
        self.assertTrue(data["deduplicated"])

    def test_retry_failed_url_recording(self):
        """POST /media/{id}/retry re-queues a failed URL import cleanly in place."""
        media_service.upsert_recording_meta(
            recording_id="rec-retry-1",
            original_filename="https://example.com/flaky.mp4",
            saved_filename="rec-retry-1.mp4",
            media_type="video",
            status="failed",
            error_message="Temporary timeout",
            source_url="https://example.com/flaky.mp4",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        with patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)):
            with patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)):
                with patch("app.api.media.run_url_ingestion_background") as mock_bg:
                    resp = self.client.post("/media/rec-retry-1/retry?async_process=true")

        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp.json()["recording_id"], "rec-retry-1")
        meta = media_service.get_recording_meta("rec-retry-1", db_path=self.db_path)
        self.assertEqual(meta["status"], "processing")
        self.assertIsNone(meta["error_message"])
        mock_bg.assert_called_once()

    def test_end_to_end_url_ingestion_chromadb_playback_and_rag(self):
        """
        Full pipeline verification:
        URL download -> pipeline -> ChromaDB -> Range playback -> RAG query with exact timestamps.
        """
        rec_id = "rec-e2e-url-01"
        media_file = self.upload_dir / f"{rec_id}.mp4"
        media_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\xab" * 2048)

        # Isolated ChromaDB collection
        chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
        test_col = chroma_client.get_or_create_collection(
            name="echotrace_e2e_url",
            metadata={"hnsw:space": "cosine"},
        )

        fake_transcript = {
            "text": "Welcome to EchoTrace. Today we explore semantic audio search.",
            "language": "en",
            "segments": [
                {"start": 0.0, "end": 8.5, "text": "Welcome to EchoTrace."},
                {"start": 8.5, "end": 18.2, "text": "Today we explore semantic audio search."},
            ],
        }
        fake_vec = [0.05] * 768

        with patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u), \
             patch("app.services.url_providers.URLSourceResolver.resolve_and_download") as mock_resolve, \
             patch("app.services.pipeline_service.extract_audio_from_video", return_value=str(self.tmp_path / "a.wav")), \
             patch("app.services.pipeline_service.transcribe_audio", return_value=fake_transcript), \
             patch("app.services.pipeline_service.embed_document", return_value=fake_vec), \
             patch("app.services.vector_store_service.get_vector_collection", return_value=test_col), \
             patch("app.services.retrieval_service.get_vector_collection", return_value=test_col), \
             patch("app.services.retrieval_service.embed_query", return_value=fake_vec), \
             patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path), \
             patch("app.services.media_service.UPLOAD_DIR", self.upload_dir), \
             patch("app.api.media.get_media_file_path", side_effect=lambda rid: media_service.get_media_file_path(rid)), \
             patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)), \
             patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)):

            # Create dummy extracted WAV for pipeline file size check
            (self.tmp_path / "a.wav").write_bytes(b"RIFF\x00\x00\x00\x00WAVEfmt " + b"\x00" * 100)

            from app.services.url_providers import ProviderDownloadResult, SourceMetadata
            mock_resolve.return_value = ProviderDownloadResult(
                file_path=media_file,
                extension=".mp4",
                media_type="video",
                metadata=SourceMetadata(
                    url="https://www.youtube.com/watch?v=demo1234567",
                    provider="yt_dlp",
                    platform="youtube",
                    availability="supported",
                    title="Semantic Audio Search Talk",
                    thumbnail_url="https://i.ytimg.com/vi/demo1234567/hqdefault.jpg",
                    duration_seconds=18.2,
                    media_type="video",
                ),
            )

            media_service.upsert_recording_meta(
                recording_id=rec_id,
                original_filename="https://www.youtube.com/watch?v=demo1234567",
                saved_filename=f"{rec_id}.mp4",
                media_type="video",
                status="processing",
                owner_user_id=self.test_user["id"],
                db_path=self.db_path,
            )

            from app.api.media import run_url_ingestion_background
            run_url_ingestion_background("https://www.youtube.com/watch?v=demo1234567", rec_id)

            # 1. Recording metadata & playback Range request
            meta = media_service.get_recording_meta(rec_id, db_path=self.db_path)
            self.assertEqual(meta["status"], "ready")
            self.assertEqual(meta["media_type"], "video")
            self.assertEqual(meta["original_filename"], "Semantic Audio Search Talk")

            stream_resp = self.client.get(f"/media/stream/{rec_id}", headers={"Range": "bytes=0-127"})
            self.assertEqual(stream_resp.status_code, status.HTTP_206_PARTIAL_CONTENT)
            self.assertEqual(len(stream_resp.content), 128)

            # 2. RAG Q&A with exact retrieved timestamp evidence
            mock_groq = MagicMock()
            mock_choice = MagicMock()
            mock_choice.message.content = json.dumps({
                "answer": "The recording explores semantic audio search on EchoTrace.",
                "used_source_indices": [1],
                "abstain": False,
            })
            mock_groq.chat.completions.create.return_value.choices = [mock_choice]

            with patch("app.services.rag_service.get_groq_client", return_value=mock_groq):
                rag_resp = self.client.post(
                    "/api/rag/ask",
                    json={"query": "What is explored today?", "recording_id": rec_id, "top_k": 5},
                )

            self.assertEqual(rag_resp.status_code, status.HTTP_200_OK)
            rag_data = rag_resp.json()
            self.assertTrue(rag_data["has_evidence"])
            self.assertEqual(rag_data["sources"][0]["recording_id"], rec_id)
            self.assertEqual(rag_data["sources"][0]["start"], 0.0)
            self.assertEqual(rag_data["sources"][0]["end"], 18.2)
            self.assertEqual(rag_data["sources"][0]["timestamp_range"], "00:00–00:18")


if __name__ == "__main__":
    unittest.main(verbosity=2)
