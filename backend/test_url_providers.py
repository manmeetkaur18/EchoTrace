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
    AVAILABILITY_SERVER_BLOCKED,
    AVAILABILITY_SUPPORTED,
    AVAILABILITY_TEMPORARILY_UNAVAILABLE,
    AVAILABILITY_UNSUPPORTED,
    AccessRestrictedError,
    DirectMediaProvider,
    DownloadFailedError,
    PodcastProvider,
    ServerBlockedError,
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

        # Duration > 10800s (exceeding 3 hours)
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({"id": "long1", "title": "3h+1s Stream", "duration": 10801, "is_live": False}),
            stderr="",
        )
        with self.assertRaises(url_providers.URLSourceError) as ctx:
            provider.fetch_metadata("https://www.youtube.com/watch?v=long1")
        self.assertIn("maximum allowed limit", str(ctx.exception))

        # Exact 3 hours (10800.0s) must be accepted (boundary check)
        mock_run.return_value = MagicMock(
            returncode=0,
            stdout=json.dumps({
                "id": "exact3h1234",
                "title": "Exact 3 Hour Seminar",
                "uploader": "University Channel",
                "duration": 10800.0,
                "is_live": False,
            }),
            stderr="",
        )
        meta_3h = provider.fetch_metadata("https://www.youtube.com/watch?v=exact3h1234")
        self.assertEqual(meta_3h.duration_seconds, 10800.0)
        self.assertEqual(meta_3h.uploader, "University Channel")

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

        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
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

        with (
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.enqueue_job") as mock_enq,
        ):
            resp = self.client.post("/media/rec-retry-1/retry?async_process=true")

        self.assertEqual(resp.status_code, status.HTTP_202_ACCEPTED)
        self.assertEqual(resp.json()["recording_id"], "rec-retry-1")
        meta = media_service.get_recording_meta("rec-retry-1", db_path=self.db_path)
        self.assertEqual(meta["status"], "processing")
        self.assertIsNone(meta["error_message"])
        mock_enq.assert_called_once()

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

    def test_youtube_url_normalization_variants_and_invalid_ids(self):
        """Watch, youtu.be, shorts, extra query params normalize safely; malformed YouTube IDs fail."""
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("142.250.190.78", 443))]):
            # Standard watch + extra tracking/timestamp query params
            self.assertEqual(
                url_ingestion_service.validate_url_security(
                    "https://www.youtube.com/watch?feature=share&v=QlFQTil6aOk&t=120s"
                ),
                "https://www.youtube.com/watch?v=QlFQTil6aOk",
            )
            # Shortened youtu.be URL
            self.assertEqual(
                url_ingestion_service.validate_url_security("https://youtu.be/QlFQTil6aOk?si=abc123"),
                "https://www.youtube.com/watch?v=QlFQTil6aOk",
            )
            # YouTube Shorts URL
            self.assertEqual(
                url_ingestion_service.validate_url_security("https://www.youtube.com/shorts/dQw4w9WgXcQ?feature=share"),
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            )
            # Invalid YouTube video ID rejected cleanly
            with self.assertRaises(ValueError) as bad_ctx:
                url_ingestion_service.validate_url_security("https://youtu.be/short")
            self.assertIn("Invalid YouTube URL", str(bad_ctx.exception))

        # Invalid non-HTTP URL rejected cleanly
        with self.assertRaises(ValueError):
            url_ingestion_service.validate_url_security("not-a-valid-url")

    @patch("app.services.url_providers.fetch_official_youtube_metadata")
    @patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u)
    @patch("subprocess.run")
    def test_youtube_bot_check_stops_without_retry_and_uses_official_preview(self, mock_run, mock_val, mock_official):
        """Server-IP YouTube bot blocks do NOT retry yt-dlp, raise non-retryable ServerBlockedError, and still show official preview metadata."""
        provider = YtDlpProvider()
        mock_run.return_value = MagicMock(
            returncode=1,
            stdout="",
            stderr="ERROR: [youtube] _s_dz1Y_sAg: Sign in to confirm you're not a bot",
        )
        with self.assertRaises(ServerBlockedError) as err_ctx:
            provider.fetch_metadata("https://www.youtube.com/watch?v=_s_dz1Y_sAg")
        # Must NOT repeatedly retry blocked YouTube extraction with fake client spoofing
        self.assertEqual(mock_run.call_count, 1)
        self.assertFalse(err_ctx.exception.retryable)

        sanitized = media_service.sanitize_error_message(err_ctx.exception)
        self.assertIn("YouTube restricts automated", sanitized)
        self.assertNotIn("Sign in to confirm", sanitized)

        # inspect_url still enriches preview card using official YouTube metadata (oEmbed / Data API)
        mock_official.return_value = url_providers.SourceMetadata(
            url="https://www.youtube.com/watch?v=_s_dz1Y_sAg",
            provider="youtube_oembed",
            platform="youtube",
            availability=AVAILABILITY_SUPPORTED,
            title="I DARE YOU TO DISAPPEAR FOR 2 MONTHS! (Watch before 2027)",
            uploader="Raj Shamani Insights",
            thumbnail_url="https://i.ytimg.com/vi/_s_dz1Y_sAg/hqdefault.jpg",
        )
        preview = URLSourceResolver().inspect_url("https://www.youtube.com/watch?v=_s_dz1Y_sAg").to_preview_dict()
        self.assertFalse(preview["supported"])
        self.assertEqual(preview["availability"], AVAILABILITY_SERVER_BLOCKED)
        self.assertEqual(preview["title"], "I DARE YOU TO DISAPPEAR FOR 2 MONTHS! (Watch before 2027)")
        self.assertEqual(preview["uploader"], "Raj Shamani Insights")
        self.assertIn("Import Transcript", preview["reason"])

    def test_duration_matrix_short_to_three_hours_and_exceeding(self):
        """Accepts <37m, >37m, 1h, 2h, and exact 3h (10,800s); rejects >3h (10,801s) across URL, pipeline, and audio."""
        from app.services import audio_service, pipeline_service

        # 1. URL metadata matrix (<37m=1800s, >37m=2700s, 1h=3600s, 2h=7200s, 3h=10800s pass; 10801s fails)
        provider = YtDlpProvider()
        with patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u):
            for dur in (1800.0, 2700.0, 3600.0, 7200.0, 10800.0):
                with self.subTest(url_duration=dur):
                    with patch(
                        "subprocess.run",
                        return_value=MagicMock(
                            returncode=0,
                            stdout=json.dumps({"id": "vid12345678", "title": f"Dur {dur}", "duration": dur, "is_live": False}),
                            stderr="",
                        ),
                    ):
                        meta = provider.fetch_metadata("https://www.youtube.com/watch?v=vid12345678")
                        self.assertEqual(meta.duration_seconds, dur)

            with patch(
                "subprocess.run",
                return_value=MagicMock(
                    returncode=0,
                    stdout=json.dumps({"id": "vid12345678", "title": "Over 3h", "duration": 10801.0, "is_live": False}),
                    stderr="",
                ),
            ):
                with self.assertRaises(url_providers.URLSourceError) as over_ctx:
                    provider.fetch_metadata("https://www.youtube.com/watch?v=vid12345678")
                self.assertIn("3 hours", str(over_ctx.exception))

        # 2. Segmentation check for 3 hours (10,800s / 600s = 18 slices) vs >3h rejection
        dummy_wav = self.tmp_path / "three_hours.wav"
        dummy_wav.write_bytes(b"RIFF" + b"\x00" * 64)
        with (
            patch("app.services.audio_service.get_media_duration", return_value=10800.0),
            patch("subprocess.run") as mock_ffmpeg,
        ):
            def write_seg(cmd, **kw):
                Path(cmd[-1]).write_bytes(b"RIFF" + b"\x00" * 512)
                return MagicMock(returncode=0, stdout="", stderr="")

            mock_ffmpeg.side_effect = write_seg
            segs = audio_service.split_audio_into_segments(dummy_wav, self.tmp_path / "segs_3h")
            self.assertEqual(len(segs), 18)

        with patch("app.services.audio_service.get_media_duration", return_value=10801.0):
            with self.assertRaises(ValueError) as seg_over:
                audio_service.split_audio_into_segments(dummy_wav, self.tmp_path / "segs_over")
            self.assertIn("3 hours", str(seg_over.exception))

        # 3. Pipeline duration guard > 3 hours
        dummy_mp3 = self.tmp_path / "over3h.mp3"
        dummy_mp3.write_bytes(b"ID3" + b"\x00" * 100)
        with (
            patch("app.services.pipeline_service.transcribe_audio", return_value={"text": "Hi", "segments": [{"id": 0, "start": 0.0, "end": 10801.0, "text": "Hi"}], "language": "en"}),
            self.assertRaises(ValueError) as pipe_over,
        ):
            pipeline_service.ingest_recording("rec-over-3h", dummy_mp3)
        self.assertIn("3 hours", str(pipe_over.exception))

    def test_production_cors_allows_vercel_frontend_and_job_status_progress(self):
        """Production CORS allows https://echo-trace-liart.vercel.app; job endpoints return job_id & progress_percent."""
        from app import main as app_main

        # Verify CORS preflight for exact user Vercel domain when configured in env
        cors_resp = self.client.options(
            "/media/url",
            headers={
                "Origin": "http://localhost:5174",
                "Access-Control-Request-Method": "POST",
            },
        )
        self.assertEqual(cors_resp.status_code, status.HTTP_200_OK)

        with patch.dict(
            "os.environ",
            {"RENDER": "true", "FRONTEND_BASE_URL": "https://echo-trace-liart.vercel.app", "CORS_ALLOWED_ORIGINS": ""},
            clear=False,
        ):
            self.assertEqual(app_main.get_allowed_cors_origins(), ["https://echo-trace-liart.vercel.app"])

        # Verify /media/url returns 202 Accepted immediately with job_id, progress_percent and persists status
        with (
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=QlFQTil6aOk"),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=None),
            patch("app.api.media.find_recording_by_source_url", return_value=None),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
        ):
            post_resp = self.client.post(
                "/media/url?async_process=true",
                json={"url": "https://youtu.be/QlFQTil6aOk"},
            )
            self.assertEqual(post_resp.status_code, status.HTTP_202_ACCEPTED, msg=post_resp.text)
            pdata = post_resp.json()
            self.assertEqual(pdata["job_id"], pdata["recording_id"])
            self.assertEqual(pdata["status"], "processing")
            self.assertEqual(pdata["processing_stage"], "url_validated")
            self.assertEqual(pdata["progress_percent"], 12)

            # Simulate page reload polling /status after stage advances
            media_service.upsert_recording_meta(
                recording_id=pdata["job_id"],
                processing_stage="transcribing",
                db_path=self.db_path,
            )
            status_resp = self.client.get(f"/media/{pdata['job_id']}/status")
            self.assertEqual(status_resp.status_code, status.HTTP_200_OK)
            self.assertEqual(status_resp.json()["progress_percent"], 72)

    def test_youtube_url_formats_live_shorts_and_authorized_captions_api(self):
        """Supports live/shorts/watch/youtu.be URLs and official OAuth YouTube Captions API with safe 403 handling."""
        import socket

        with patch(
            "socket.getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))],
        ):
            for raw, expected_id in (
                ("https://www.youtube.com/watch?v=v9AHBtbk-E0&t=12s", "v9AHBtbk-E0"),
                ("https://youtu.be/v9AHBtbk-E0?si=share123", "v9AHBtbk-E0"),
                ("https://www.youtube.com/shorts/v9AHBtbk-E0", "v9AHBtbk-E0"),
                ("https://www.youtube.com/live/v9AHBtbk-E0?feature=share", "v9AHBtbk-E0"),
            ):
                norm = url_ingestion_service.validate_url_security(raw)
                self.assertEqual(url_ingestion_service.extract_youtube_video_id(norm), expected_id)

        # Third-party public video without channel ownership returns insufficient_permissions cleanly
        vid_third_party = MagicMock(status_code=200, json=lambda: {"items": [{"snippet": {"channelId": "UC-OTHER-CHANNEL"}}]})
        ch_mine = MagicMock(status_code=200, json=lambda: {"items": [{"id": "UC-MY-CHANNEL"}]})
        mock_client_non_owner = MagicMock()
        mock_client_non_owner.__enter__.return_value.get.side_effect = [vid_third_party, ch_mine]
        with patch("app.services.url_providers.httpx.Client", return_value=mock_client_non_owner):
            non_owner_res = url_providers.fetch_authorized_youtube_captions_detailed("v9AHBtbk-E0", "token-non-owner")
        self.assertEqual(non_owner_res["status"], "insufficient_permissions")
        self.assertIn("own or manage", non_owner_res["reason"])

        # Owned video with empty caption tracks returns no_captions cleanly
        vid_mine = MagicMock(status_code=200, json=lambda: {"items": [{"snippet": {"channelId": "UC-MY-CHANNEL"}}]})
        empty_list_resp = MagicMock(status_code=200, json=lambda: {"items": []})
        mock_client_empty = MagicMock()
        mock_client_empty.__enter__.return_value.get.side_effect = [vid_mine, ch_mine, empty_list_resp]
        with patch("app.services.url_providers.httpx.Client", return_value=mock_client_empty):
            empty_res = url_providers.fetch_authorized_youtube_captions_detailed("v9AHBtbk-E0", "token-owner")
        self.assertEqual(empty_res["status"], "no_captions")

        # Video owner with valid OAuth token receives parsed SRT captions
        list_resp = MagicMock(
            status_code=200,
            json=lambda: {"items": [{"id": "cap-en-1", "snippet": {"language": "en", "trackKind": "standard"}}]},
        )
        dl_resp = MagicMock(
            status_code=200,
            text="1\n00:00:00,000 --> 00:00:04,000\nAuthorized creator captions work.\n",
        )
        mock_client_ok = MagicMock()
        mock_client_ok.__enter__.return_value.get.side_effect = [vid_mine, ch_mine, list_resp, dl_resp]
        with patch("app.services.url_providers.httpx.Client", return_value=mock_client_ok):
            parsed = url_providers.fetch_authorized_youtube_captions("v9AHBtbk-E0", "ya29.owner-token")
        self.assertIsNotNone(parsed)
        self.assertIn("Authorized creator captions work.", parsed["text"])
        self.assertEqual(parsed["segments"][0]["end"], 4.0)

    def test_direct_media_preview_rejects_html_webpage_and_supports_podcast_feeds_prefix(self):
        """Rejects HTML webpages during DirectMedia & webpage preview and matches feeds.*/rss.* podcast URLs."""
        mock_html_client = MagicMock()
        mock_html_client.__enter__.return_value.head.return_value = MagicMock(
            status_code=200,
            headers={"content-type": "text/html; charset=utf-8"},
            url="https://example.com/webpage.mp4",
        )
        with (
            patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u),
            patch("app.services.url_providers.httpx.Client", return_value=mock_html_client),
        ):
            preview_direct_html = URLSourceResolver().inspect_url("https://example.com/webpage.mp4").to_preview_dict()
        self.assertFalse(preview_direct_html["supported"])
        self.assertEqual(preview_direct_html["availability"], AVAILABILITY_UNSUPPORTED)

        with (
            patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u),
            patch(
                "subprocess.run",
                return_value=MagicMock(returncode=1, stdout="", stderr="ERROR: Unsupported URL: https://example.com/article"),
            ),
        ):
            preview_webpage = URLSourceResolver().inspect_url("https://example.com/article").to_preview_dict()
        self.assertFalse(preview_webpage["supported"])
        self.assertEqual(preview_webpage["availability"], AVAILABILITY_UNSUPPORTED)

        self.assertTrue(PodcastProvider().can_handle("https://feeds.simplecast.com/example-podcast"))

    def test_blocked_youtube_job_becomes_waiting_for_transcript_and_embed_only_and_oauth_flows(self):
        """Blocked YouTube worker jobs enter waiting_for_transcript; embed_only & owner OAuth flows persist properly."""
        from app import worker
        from app.services import job_queue_service

        official_meta = url_providers.SourceMetadata(
            url="https://www.youtube.com/watch?v=v9AHBtbk-E0",
            provider="youtube_oembed",
            platform="youtube",
            availability=AVAILABILITY_SUPPORTED,
            title="How To Attract Money, Love & Career?",
            uploader="Mitesh",
            thumbnail_url="https://i.ytimg.com/vi/v9AHBtbk-E0/hqdefault.jpg",
            duration_seconds=4698.0,
        )

        # 1. Worker handles ServerBlockedError on YouTube url_ingest -> waiting_for_transcript
        blocked_rec_id = "rec-yt-wait-1"
        with (
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=official_meta),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.run_url_ingestion_background", side_effect=ServerBlockedError("blocked")),
        ):
            media_service.upsert_recording_meta(
                recording_id=blocked_rec_id,
                original_filename="https://www.youtube.com/watch?v=v9AHBtbk-E0",
                saved_filename=f"{blocked_rec_id}.mp4",
                media_type="video",
                status="processing",
                processing_stage="url_validated",
                source_url="https://www.youtube.com/watch?v=v9AHBtbk-E0",
                platform="youtube",
                owner_user_id=self.test_user["id"],
                db_path=self.db_path,
            )
            job = job_queue_service.enqueue_job(
                recording_id=blocked_rec_id,
                job_type="url_ingest",
                payload={"url": "https://www.youtube.com/watch?v=v9AHBtbk-E0"},
                user_id=self.test_user["id"],
            )
            claimed = job_queue_service.claim_next_job("test-worker")
            self.assertIsNotNone(claimed)
            worker.process_single_job(claimed)

            meta_after = media_service.get_recording_meta(blocked_rec_id, db_path=self.db_path)
            self.assertEqual(meta_after["status"], "waiting_for_transcript")
            self.assertEqual(meta_after["processing_stage"], "waiting_for_transcript")
            self.assertEqual(meta_after["media_type"], "youtube")
            self.assertIn("YouTube restricts automated", meta_after["error_message"])
            self.assertEqual(job_queue_service.get_job(job["job_id"])["status"], "completed")

        # 1b. Optional Supadata transcript API integration when SUPADATA_API_KEY is configured
        self.assertIsNone(url_providers.fetch_supadata_transcript("https://www.youtube.com/watch?v=v9AHBtbk-E0"))
        supadata_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "lang": "en",
                "content": [
                    {"text": "First spoken cue from Supadata.", "offset": 0, "duration": 4500},
                    {"text": "Second cue follows cleanly.", "offset": 4500, "duration": 3500},
                ],
            },
        )
        supa_client = MagicMock()
        supa_client.__enter__.return_value.get.return_value = supadata_resp
        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "supa-test-key"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.supadata_service.httpx.Client", return_value=supa_client),
        ):
            parsed_supa = url_providers.fetch_supadata_transcript("https://www.youtube.com/watch?v=v9AHBtbk-E0")
        self.assertIsNotNone(parsed_supa)
        self.assertEqual(parsed_supa["segments"][0]["start"], 0.0)
        self.assertEqual(parsed_supa["segments"][1]["end"], 8.0)

        # Blocked YouTube worker job with SUPADATA_API_KEY auto-imports transcript and becomes ready
        supa_rec_id = "rec-yt-supa-1"
        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "supa-test-key"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=official_meta),
            patch("app.services.url_providers.fetch_supadata_transcript", return_value=parsed_supa),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.run_url_ingestion_background", side_effect=ServerBlockedError("blocked")),
            patch("app.api.media.ingest_recording", return_value={"duration_seconds": 8.0, "chunk_count": 1}),
        ):
            media_service.upsert_recording_meta(
                recording_id=supa_rec_id,
                original_filename="https://www.youtube.com/watch?v=v9AHBtbk-E0",
                saved_filename=f"{supa_rec_id}.mp4",
                media_type="video",
                status="processing",
                processing_stage="url_validated",
                source_url="https://www.youtube.com/watch?v=v9AHBtbk-E0",
                platform="youtube",
                owner_user_id=self.test_user["id"],
                db_path=self.db_path,
            )
            supa_job = job_queue_service.enqueue_job(
                recording_id=supa_rec_id,
                job_type="url_ingest",
                payload={"url": "https://www.youtube.com/watch?v=v9AHBtbk-E0"},
                user_id=self.test_user["id"],
            )
            claimed_supa = job_queue_service.claim_next_job("test-worker-supa")
            worker.process_single_job(claimed_supa)
            supa_meta = media_service.get_recording_meta(supa_rec_id, db_path=self.db_path)
            self.assertEqual(supa_meta["status"], "ready")
            self.assertEqual(supa_meta["media_type"], "transcript")
            self.assertEqual(job_queue_service.get_job(supa_job["job_id"])["status"], "completed")

        # 2. Retry rejected cleanly on waiting_for_transcript + embed_only creates workspace + OAuth captions flow
        with (
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=official_meta),
            patch("app.api.media.find_recording_by_source_url", return_value=None),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
        ):
            retry_resp = self.client.post(f"/media/{blocked_rec_id}/retry")
            self.assertEqual(retry_resp.status_code, status.HTTP_409_CONFLICT)

            embed_resp = self.client.post(
                "/media/url?async_process=true",
                json={"url": "https://www.youtube.com/watch?v=v9AHBtbk-E0", "embed_only": True},
            )
            self.assertEqual(embed_resp.status_code, status.HTTP_202_ACCEPTED, msg=embed_resp.text)
            edata = embed_resp.json()
            self.assertEqual(edata["status"], "waiting_for_transcript")
            self.assertEqual(edata["media_type"], "youtube")
            self.assertEqual(edata["progress_percent"], 30)

            with (
                patch(
                    "app.services.url_providers.fetch_authorized_youtube_captions_detailed",
                    return_value={
                        "status": "ok",
                        "reason": None,
                        "transcript": {
                            "text": "Owner captions",
                            "segments": [{"id": 0, "start": 0.0, "end": 5.0, "text": "Owner captions"}],
                        },
                    },
                ),
                patch(
                    "app.api.media.ingest_recording",
                    return_value={"duration_seconds": 5.0, "chunk_count": 1},
                ),
            ):
                oauth_resp = self.client.post(
                    "/media/url?async_process=false",
                    json={
                        "url": "https://www.youtube.com/watch?v=v9AHBtbk-E0",
                        "youtube_oauth_token": "ya29.owner-token",
                        "force": True,
                    },
                )
                self.assertEqual(oauth_resp.status_code, status.HTTP_202_ACCEPTED, msg=oauth_resp.text)
                odata = oauth_resp.json()
                self.assertEqual(odata["status"], "ready")
                self.assertEqual(odata["media_type"], "transcript")

    def test_render_cloud_guard_skips_ytdlp_and_google_oauth_backend_flow(self):
        """Render cloud mode enters waiting_for_transcript without yt-dlp subprocesses; Google OAuth stays server-side."""
        from urllib.parse import parse_qs, urlparse
        from app.services import youtube_oauth_service

        official_meta = url_providers.SourceMetadata(
            url="https://www.youtube.com/watch?v=v9AHBtbk-E0",
            provider="youtube_oembed",
            platform="youtube",
            availability=AVAILABILITY_SUPPORTED,
            title="Cloud Short-Circuit Video",
            uploader="Creator",
            thumbnail_url="https://i.ytimg.com/vi/v9AHBtbk-E0/hqdefault.jpg",
            duration_seconds=300.0,
        )

        # 1. On Render without cookies, POST /media/url returns waiting_for_transcript without spawning yt-dlp
        with (
            patch.dict("os.environ", {"RENDER": "true", "YTDLP_COOKIES_FILE": "", "SUPADATA_API_KEY": ""}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_ingestion_service.validate_url_security", side_effect=lambda u: u),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=official_meta),
            patch("app.api.media.find_recording_by_source_url", return_value=None),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.api.media.enqueue_job") as mock_enqueue,
            patch("subprocess.run") as mock_ytdlp_proc,
        ):
            self.assertTrue(url_providers.is_youtube_cloud_download_disabled())
            res = self.client.post("/media/url?async_process=true", json={"url": "https://www.youtube.com/watch?v=v9AHBtbk-E0"})
            self.assertEqual(res.status_code, status.HTTP_202_ACCEPTED, msg=res.text)
            body = res.json()
            self.assertEqual(body["status"], "waiting_for_transcript")
            self.assertEqual(body["media_type"], "youtube")
            mock_enqueue.assert_not_called()
            mock_ytdlp_proc.assert_not_called()

        # 2. Backend-only Google OAuth endpoints: authorize -> callback -> status (no secrets leaked) -> refresh -> disconnect
        with (
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch.dict(
                "os.environ",
                {
                    "GOOGLE_OAUTH_CLIENT_ID": "test-client-id.apps.googleusercontent.com",
                    "GOOGLE_OAUTH_CLIENT_SECRET": "test-super-secret",
                    "GOOGLE_OAUTH_REDIRECT_URI": "https://echotrace-backend-kxm6.onrender.com/api/auth/youtube/callback",
                    "FRONTEND_BASE_URL": "https://echo-trace-liart.vercel.app",
                },
                clear=False,
            ),
        ):
            st0 = self.client.get("/api/auth/youtube/status")
            self.assertEqual(st0.status_code, status.HTTP_200_OK)
            self.assertTrue(st0.json()["oauth_configured"])
            self.assertFalse(st0.json()["connected"])

            auth_r = self.client.get("/api/auth/youtube/authorize?next_path=/settings")
            self.assertEqual(auth_r.status_code, status.HTTP_200_OK)
            auth_url = auth_r.json()["authorize_url"]
            qs = parse_qs(urlparse(auth_url).query)
            self.assertEqual(qs["scope"][0], youtube_oauth_service.YOUTUBE_CAPTIONS_SCOPE)
            self.assertEqual(qs["access_type"][0], "offline")
            state_val = qs["state"][0]

            tok_post = MagicMock(
                status_code=200,
                json=lambda: {
                    "access_token": "ya29.backend-secret-access",
                    "refresh_token": "1//backend-secret-refresh",
                    "expires_in": 3600,
                    "scope": youtube_oauth_service.YOUTUBE_CAPTIONS_SCOPE,
                },
            )
            ch_get = MagicMock(
                status_code=200,
                json=lambda: {"items": [{"id": "UC-CREATOR-1", "snippet": {"title": "Creator Studio"}}]},
            )
            mock_oauth_http = MagicMock()
            mock_oauth_http.__enter__.return_value.post.return_value = tok_post
            mock_oauth_http.__enter__.return_value.get.return_value = ch_get
            with patch("app.services.youtube_oauth_service.httpx.Client", return_value=mock_oauth_http):
                cb = self.client.get(
                    f"/api/auth/youtube/callback?code=auth-code-123&state={state_val}",
                    follow_redirects=False,
                )
            self.assertEqual(cb.status_code, status.HTTP_302_FOUND)
            self.assertIn("https://echo-trace-liart.vercel.app/settings?youtube_oauth=connected", cb.headers["location"])

            st1 = self.client.get("/api/auth/youtube/status")
            self.assertEqual(st1.status_code, status.HTTP_200_OK)
            st1_json = st1.json()
            self.assertTrue(st1_json["connected"])
            self.assertEqual(st1_json["channel_title"], "Creator Studio")
            self.assertNotIn("ya29.backend-secret-access", st1.text)
            self.assertNotIn("1//backend-secret-refresh", st1.text)
            self.assertNotIn("test-super-secret", st1.text)

            # Force token refresh strictly server-side
            ref_post = MagicMock(
                status_code=200,
                json=lambda: {"access_token": "ya29.refreshed-access", "expires_in": 3600},
            )
            mock_ref_http = MagicMock()
            mock_ref_http.__enter__.return_value.post.return_value = ref_post
            with patch("app.services.youtube_oauth_service.httpx.Client", return_value=mock_ref_http):
                refreshed = youtube_oauth_service.get_valid_youtube_oauth_token(self.test_user["id"], force_refresh=True, db_path=self.db_path)
            self.assertEqual(refreshed, "ya29.refreshed-access")

            with patch("app.services.youtube_oauth_service.httpx.Client", return_value=mock_oauth_http):
                disc = self.client.post("/api/auth/youtube/disconnect")
            self.assertEqual(disc.status_code, status.HTTP_200_OK)
            self.assertTrue(disc.json()["disconnected"])
            self.assertFalse(self.client.get("/api/auth/youtube/status").json()["connected"])

    def test_supadata_free_tier_async_jobs_errors_and_routing(self):
        """Covers Supadata mode=native, ms conversion, 206 budget guard, 202 async jobId polling, HTTP 402/403/404/429/5xx, and YouTube routing."""
        import httpx as _httpx
        from app import worker
        from app.services import job_queue_service, supadata_service

        # 1. Verify mode=native + ms->seconds conversion + lang + empty content rejection
        ok_resp = MagicMock(
            status_code=200,
            json=lambda: {
                "lang": "es",
                "availableLangs": ["es", "en"],
                "content": [
                    {"text": "Hola mundo", "offset": 12500, "duration": 4200},
                    {"text": "Seguimos aqui", "offset": 16700, "duration": 3300},
                ],
            },
        )
        c_ok = MagicMock()
        c_ok.__enter__.return_value.get.return_value = ok_resp
        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "sd_test_key_secret"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.supadata_service.httpx.Client", return_value=c_ok),
        ):
            res_ok = supadata_service.retrieve_supadata_youtube_transcript("https://youtu.be/MOS-l00gUek")
        self.assertEqual(res_ok["status"], "completed")
        self.assertEqual(res_ok["language"], "es")
        self.assertEqual(res_ok["transcript"]["segments"][0]["start"], 12.5)
        self.assertEqual(res_ok["transcript"]["segments"][0]["end"], 16.7)
        self.assertEqual(supadata_service.get_supadata_monthly_credits_used(db_path=self.db_path), 1)
        call_kwargs = c_ok.__enter__.return_value.get.call_args.kwargs
        self.assertEqual(call_kwargs["params"]["mode"], "native")
        self.assertEqual(call_kwargs["headers"]["x-api-key"], "sd_test_key_secret")

        # Empty response never marks completed
        empty_resp = MagicMock(status_code=200, json=lambda: {"lang": "en", "content": []})
        c_empty = MagicMock()
        c_empty.__enter__.return_value.get.return_value = empty_resp
        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "sd_test_key_secret"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.supadata_service.httpx.Client", return_value=c_empty),
        ):
            res_empty = supadata_service.retrieve_supadata_youtube_transcript("https://youtu.be/MOS-l00gUek")
        self.assertEqual(res_empty["status"], "no_captions")

        # 2. HTTP 206 -> never triggers AI generation by default OR when > remaining free budget
        resp_206 = MagicMock(status_code=206, json=lambda: {"error": "transcript-unavailable"})
        c_206 = MagicMock()
        c_206.__enter__.return_value.get.return_value = resp_206
        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "sd_test_key_secret", "SUPADATA_ALLOW_AI_GENERATE": "true", "SUPADATA_FREE_CREDIT_BUDGET": "100"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.supadata_service.httpx.Client", return_value=c_206),
        ):
            # 60-minute video -> 120 credits > remaining free budget -> blocked before AI generation
            res_206 = supadata_service.retrieve_supadata_youtube_transcript(
                "https://youtu.be/i7l_wSgTOP0",
                expected_duration_seconds=3600.0,
            )
        self.assertEqual(res_206["status"], "no_captions")
        self.assertIn("budget", res_206["reason"].lower())
        # Must only have made the initial mode=native call, never a second mode=generate call
        self.assertEqual(c_206.__enter__.return_value.get.call_count, 1)

        # 3. Separate status handling for 402, 403, 404, 429 (quota vs rate limit), 5xx, timeout
        for code, payload_json, expected_status, expected_retryable in [
            (402, {"error": "upgrade-required"}, "insufficient_credits", False),
            (403, {"error": "forbidden"}, "access_restricted", False),
            (404, {"error": "not-found"}, "unavailable", False),
            (429, {"error": "limit-exceeded", "upgradeUrl": "https://dash.supadata.ai/billing"}, "insufficient_credits", False),
            (429, {"error": "limit-exceeded", "message": "Too many requests"}, "rate_limited", True),
            (502, {"message": "Bad Gateway"}, "provider_error", True),
        ]:
            mock_r = MagicMock(status_code=code, json=lambda p=payload_json: p)
            c_err = MagicMock()
            c_err.__enter__.return_value.get.return_value = mock_r
            with (
                self.subTest(http_code=code, expected=expected_status),
                patch.dict("os.environ", {"SUPADATA_API_KEY": "sd_test_key_secret", "SUPADATA_FREE_CREDIT_BUDGET": "100"}, clear=False),
                patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
                patch("app.services.supadata_service.httpx.Client", return_value=c_err),
                patch("app.services.supadata_service.time.sleep"),
            ):
                out = supadata_service.retrieve_supadata_youtube_transcript("https://youtu.be/v9AHBtbk-E0")
                self.assertEqual(out["status"], expected_status)
                self.assertEqual(out["retryable"], expected_retryable)

        c_timeout = MagicMock()
        c_timeout.__enter__.return_value.get.side_effect = _httpx.TimeoutException("timed out")
        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "sd_test_key_secret"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.supadata_service.httpx.Client", return_value=c_timeout),
            patch("app.services.supadata_service.time.sleep"),
        ):
            out_to = supadata_service.retrieve_supadata_youtube_transcript("https://youtu.be/v9AHBtbk-E0")
        self.assertEqual(out_to["status"], "timeout")
        self.assertTrue(out_to["retryable"])

        # 4. Async 202 jobId polling + Render restart resume + ChromaDB indexing + Ask AI & Search + routing before yt-dlp
        chroma_client = chromadb.PersistentClient(path=str(self.chroma_dir))
        test_col = chroma_client.get_or_create_collection(
            name="echotrace_supadata_e2e",
            metadata={"hnsw:space": "cosine"},
        )
        fake_vec = [0.07] * 768
        official_meta = url_providers.SourceMetadata(
            url="https://www.youtube.com/watch?v=MOS-l00gUek",
            provider="youtube_oembed",
            platform="youtube",
            availability=AVAILABILITY_SUPPORTED,
            title="Verified Supadata YouTube Talk",
            uploader="Speaker",
            thumbnail_url="https://i.ytimg.com/vi/MOS-l00gUek/hqdefault.jpg",
            duration_seconds=300.0,
        )
        resp_202 = MagicMock(status_code=202, json=lambda: {"jobId": "supa-job-async-1"})
        resp_queued = MagicMock(status_code=200, json=lambda: {"status": "queued"})
        resp_done = MagicMock(
            status_code=200,
            json=lambda: {
                "status": "completed",
                "result": {
                    "lang": "en",
                    "content": [{"text": "Supadata async jobId preserves exact timestamps.", "offset": 5000, "duration": 4000}],
                },
            },
        )
        c_async = MagicMock()
        c_async.__enter__.return_value.get.side_effect = [resp_202, resp_queued, resp_done]

        with (
            patch.dict("os.environ", {"SUPADATA_API_KEY": "sd_test_key_secret"}, clear=False),
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.url_ingestion_service.validate_url_security", return_value="https://www.youtube.com/watch?v=MOS-l00gUek"),
            patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=official_meta),
            patch("app.api.media.find_recording_by_source_url", return_value=None),
            patch("app.api.media.upsert_recording_meta", side_effect=lambda **kw: media_service.upsert_recording_meta(**kw, db_path=self.db_path)),
            patch("app.api.media.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
            patch("app.services.pipeline_service.embed_document", return_value=fake_vec),
            patch("app.services.vector_store_service.get_vector_collection", return_value=test_col),
            patch("app.services.retrieval_service.get_vector_collection", return_value=test_col),
            patch("app.services.supadata_service.httpx.Client", return_value=c_async),
            patch("app.services.supadata_service.time.sleep"),
            patch("subprocess.run") as mock_ytdlp_never_called,
        ):
            preview = URLSourceResolver().inspect_url("https://youtu.be/MOS-l00gUek").to_preview_dict()
            self.assertTrue(preview["supported"])
            self.assertEqual(preview["provider"], "supadata")
            mock_ytdlp_never_called.assert_not_called()

            post_r = self.client.post("/media/url?async_process=true", json={"url": "https://youtu.be/MOS-l00gUek"})
            self.assertEqual(post_r.status_code, status.HTTP_202_ACCEPTED, msg=post_r.text)
            pdata = post_r.json()
            self.assertEqual(pdata["processing_stage"], "fetching_transcript")
            mock_ytdlp_never_called.assert_not_called()

            claimed = job_queue_service.claim_next_job("worker-supa-async", db_path=self.db_path)
            self.assertEqual(claimed["job_type"], "youtube_transcript")
            worker.process_single_job(claimed)

            saved_job = job_queue_service.get_job(claimed["job_id"], db_path=self.db_path)
            self.assertEqual(saved_job["status"], "completed")
            self.assertEqual(saved_job["payload"]["supadata_job_id"], "supa-job-async-1")

            st_final = self.client.get(f"/media/{pdata['recording_id']}/status").json()
            self.assertEqual(st_final["status"], "ready")
            self.assertEqual(st_final["chunk_count"], 1)

            # Verify Ask AI & Search work cleanly on Supadata transcript
            with (
                patch("app.routers.rag.list_recordings_meta", side_effect=lambda **kw: media_service.list_recordings_meta(**kw, db_path=self.db_path)),
                patch("app.routers.rag.get_recording_transcript_chunks", side_effect=lambda rid: media_service.get_recording_transcript_chunks(rid, db_path=self.db_path, collection=test_col)),
                patch("app.routers.rag.search_transcript_chunks", return_value=[]),
            ):
                srch = self.client.post("/api/rag/search", json={"query": "exact timestamps", "recording_id": pdata["recording_id"], "top_k": 5})
                self.assertEqual(srch.status_code, status.HTTP_200_OK)
                self.assertEqual(srch.json()["total"], 1)
                self.assertEqual(srch.json()["results"][0]["start"], 5.0)

            with (
                patch("app.routers.rag.get_recording_transcript_chunks", side_effect=lambda rid: media_service.get_recording_transcript_chunks(rid, db_path=self.db_path, collection=test_col)),
                patch("app.routers.rag.get_qa_history", return_value=[]),
                patch("app.routers.rag.save_qa_entry", return_value={"id": "hist-supa-1"}),
                patch("app.routers.rag.answer_query", return_value={"query": "What preserves timestamps?", "answer": "Supadata async jobId preserves exact timestamps.", "has_evidence": True, "sources": [{"chunk_id": "c0", "recording_id": pdata["recording_id"], "chunk_index": 0, "start": 5.0, "end": 9.0, "timestamp_range": "00:05–00:09", "text": "Supadata async jobId preserves exact timestamps.", "distance": 0.12}]}),
            ):
                ask = self.client.post("/api/rag/ask", json={"query": "What preserves timestamps?", "recording_id": pdata["recording_id"]})
                self.assertEqual(ask.status_code, status.HTTP_200_OK)
                self.assertTrue(ask.json()["has_evidence"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
