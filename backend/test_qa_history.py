import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import status
from fastapi.testclient import TestClient

from app.dependencies.auth import get_current_user
from app.main import app
from app.services import media_service, qa_history_service

MOCK_EVIDENCE = [
    {
        "chunk_id": "rec-a_000000",
        "recording_id": "rec-a",
        "chunk_index": 0,
        "start": 12.5,
        "end": 28.0,
        "timestamp_range": "00:12–00:28",
        "text": "The launch target is Q3.",
        "distance": 0.21,
    }
]


class TestQAHistoryService(unittest.TestCase):
    """Service-layer tests using an isolated temporary SQLite database."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="echotrace_qa_test_")
        self.db_path = Path(self.tmp_dir) / "registry.sqlite3"
        media_service.init_recordings_table(self.db_path)
        qa_history_service.init_qa_history_table(self.db_path)

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_save_and_retrieve_chronological_with_evidence(self):
        first = qa_history_service.save_qa_entry(
            recording_id="rec-alpha",
            question="What is the timeline?",
            answer="The launch target is Q3.",
            evidence=MOCK_EVIDENCE,
            has_evidence=True,
            db_path=self.db_path,
        )
        second = qa_history_service.save_qa_entry(
            recording_id="rec-alpha",
            question="Any risks mentioned?",
            answer="1. Vendor delay\n2. QA bandwidth",
            evidence=[],
            has_evidence=False,
            db_path=self.db_path,
        )

        result = qa_history_service.get_qa_history("rec-alpha", db_path=self.db_path)
        self.assertEqual(result["total"], 2)
        self.assertEqual([item["id"] for item in result["items"]], [first["id"], second["id"]])
        self.assertEqual(result["items"][0]["evidence"][0]["timestamp_range"], "00:12–00:28")
        self.assertEqual(result["items"][0]["evidence"][0]["start"], 12.5)
        self.assertTrue(result["items"][0]["has_evidence"])
        self.assertFalse(result["items"][1]["has_evidence"])

        # Pagination check
        page2 = qa_history_service.get_qa_history("rec-alpha", limit=1, offset=1, db_path=self.db_path)
        self.assertEqual(page2["total"], 2)
        self.assertEqual(len(page2["items"]), 1)
        self.assertEqual(page2["items"][0]["id"], second["id"])

    def test_recording_isolation(self):
        qa_history_service.save_qa_entry(
            recording_id="rec-alpha",
            question="Q for alpha",
            answer="A for alpha",
            evidence=[],
            db_path=self.db_path,
        )
        qa_history_service.save_qa_entry(
            recording_id="rec-beta",
            question="Q for beta",
            answer="A for beta",
            evidence=[],
            db_path=self.db_path,
        )

        alpha = qa_history_service.get_qa_history("rec-alpha", db_path=self.db_path)
        beta = qa_history_service.get_qa_history("rec-beta", db_path=self.db_path)
        self.assertEqual([i["question"] for i in alpha["items"]], ["Q for alpha"])
        self.assertEqual([i["question"] for i in beta["items"]], ["Q for beta"])

    def test_delete_single_and_clear_single_recording(self):
        item1 = qa_history_service.save_qa_entry(
            recording_id="rec-alpha",
            question="Q1",
            answer="A1",
            evidence=MOCK_EVIDENCE,
            db_path=self.db_path,
        )
        item2 = qa_history_service.save_qa_entry(
            recording_id="rec-alpha",
            question="Q2",
            answer="A2",
            evidence=[],
            db_path=self.db_path,
        )
        other = qa_history_service.save_qa_entry(
            recording_id="rec-beta",
            question="Q other",
            answer="A other",
            evidence=[],
            db_path=self.db_path,
        )

        deleted = qa_history_service.delete_qa_entry(item1["id"], db_path=self.db_path)
        self.assertTrue(deleted["deleted"])
        alpha_after_single = qa_history_service.get_qa_history("rec-alpha", db_path=self.db_path)
        self.assertEqual([i["id"] for i in alpha_after_single["items"]], [item2["id"]])

        with self.assertRaises(KeyError):
            qa_history_service.delete_qa_entry(item1["id"], db_path=self.db_path)

        cleared = qa_history_service.clear_recording_qa_history("rec-alpha", db_path=self.db_path)
        self.assertEqual(cleared["deleted_count"], 1)
        self.assertEqual(qa_history_service.get_qa_history("rec-alpha", db_path=self.db_path)["total"], 0)
        beta = qa_history_service.get_qa_history("rec-beta", db_path=self.db_path)
        self.assertEqual([i["id"] for i in beta["items"]], [other["id"]])

    def test_recording_deletion_cleans_up_qa_history(self):
        media_service.upsert_recording_meta(
            recording_id="rec-del-1",
            original_filename="one.mp3",
            media_type="audio",
            status="ready",
            db_path=self.db_path,
        )
        media_service.upsert_recording_meta(
            recording_id="rec-keep-2",
            original_filename="two.mp3",
            media_type="audio",
            status="ready",
            db_path=self.db_path,
        )
        qa_history_service.save_qa_entry(
            recording_id="rec-del-1",
            question="To be removed",
            answer="Removed answer",
            db_path=self.db_path,
        )
        qa_history_service.save_qa_entry(
            recording_id="rec-keep-2",
            question="Should remain",
            answer="Kept answer",
            db_path=self.db_path,
        )

        mock_col = MagicMock()
        mock_col.get.return_value = {"ids": []}
        media_service.delete_recording_data("rec-del-1", db_path=self.db_path, collection=mock_col)

        self.assertEqual(qa_history_service.get_qa_history("rec-del-1", db_path=self.db_path)["total"], 0)
        self.assertEqual(qa_history_service.get_qa_history("rec-keep-2", db_path=self.db_path)["total"], 1)


class TestQAHistoryRouter(unittest.TestCase):
    """API router tests isolated against a temporary SQLite database."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="echotrace_qa_router_")
        self.db_path = Path(self.tmp_dir) / "registry.sqlite3"
        media_service.init_recordings_table(self.db_path)
        qa_history_service.init_qa_history_table(self.db_path)

        # Seed a real recording row in temp DB owned by test user
        self.test_user = {
            "id": "usr-qa-test",
            "name": "QA Tester",
            "email": "qa@example.com",
            "created_at": 100.0,
        }
        media_service.upsert_recording_meta(
            recording_id="rec-router-1",
            original_filename="demo.mp4",
            media_type="video",
            status="ready",
            owner_user_id=self.test_user["id"],
            db_path=self.db_path,
        )

        # Redirect SQLite calls to temp DB and override current user
        app.dependency_overrides[get_current_user] = lambda: self.test_user
        self.patchers = [
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.services.media_service.get_media_file_path", return_value=None),
        ]
        for p in self.patchers:
            p.start()
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    @patch("app.routers.rag.answer_query")
    def test_ask_persists_then_get_delete_and_clear(self, mock_answer):
        mock_answer.return_value = {
            "query": "What is the budget?",
            "answer": "Approved with 10% increase.",
            "has_evidence": True,
            "sources": MOCK_EVIDENCE,
        }

        ask_res = self.client.post(
            "/api/rag/ask",
            json={"query": "What is the budget?", "recording_id": "rec-router-1", "top_k": 5},
        )
        self.assertEqual(ask_res.status_code, status.HTTP_200_OK)
        ask_data = ask_res.json()
        self.assertTrue(ask_data["history_saved"])
        self.assertIsNotNone(ask_data["history_id"])
        self.assertIsNotNone(ask_data["created_at"])

        # Simulate page reload / new client GET
        hist_res = self.client.get("/api/rag/history/rec-router-1")
        self.assertEqual(hist_res.status_code, status.HTTP_200_OK)
        hist_data = hist_res.json()
        self.assertEqual(hist_data["total"], 1)
        self.assertEqual(hist_data["items"][0]["id"], ask_data["history_id"])
        self.assertEqual(hist_data["items"][0]["question"], "What is the budget?")
        self.assertEqual(hist_data["items"][0]["evidence"][0]["start"], 12.5)

        # Add a second entry, delete first individually, then clear remainder
        ask_res2 = self.client.post(
            "/api/rag/ask",
            json={"query": "Second Q?", "recording_id": "rec-router-1", "top_k": 5},
        )
        self.assertEqual(ask_res2.status_code, status.HTTP_200_OK)

        del_res = self.client.delete(f"/api/rag/history/{ask_data['history_id']}")
        self.assertEqual(del_res.status_code, status.HTTP_200_OK)
        self.assertTrue(del_res.json()["deleted"])

        after_del = self.client.get("/api/rag/history/rec-router-1").json()
        self.assertEqual(after_del["total"], 1)
        self.assertEqual(after_del["items"][0]["id"], ask_res2.json()["history_id"])

        clear_res = self.client.delete("/api/rag/history/recording/rec-router-1")
        self.assertEqual(clear_res.status_code, status.HTTP_200_OK)
        self.assertEqual(clear_res.json()["deleted_count"], 1)

        after_clear = self.client.get("/api/rag/history/rec-router-1").json()
        self.assertEqual(after_clear["total"], 0)
        self.assertEqual(after_clear["items"], [])

    @patch("app.routers.rag.answer_query")
    def test_failed_rag_does_not_save_history(self, mock_answer):
        mock_answer.side_effect = RuntimeError("Groq upstream timeout")
        res = self.client.post(
            "/api/rag/ask",
            json={"query": "Will this save?", "recording_id": "rec-router-1"},
        )
        self.assertEqual(res.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

        hist_res = self.client.get("/api/rag/history/rec-router-1").json()
        self.assertEqual(hist_res["total"], 0)

    @patch("app.routers.rag.save_qa_entry")
    @patch("app.routers.rag.answer_query")
    def test_persistence_failure_still_returns_generated_answer(self, mock_answer, mock_save):
        mock_answer.return_value = {
            "query": "Q?",
            "answer": "Generated even if DB fails.",
            "has_evidence": False,
            "sources": [],
        }
        mock_save.side_effect = OSError("disk full")

        res = self.client.post(
            "/api/rag/ask",
            json={"query": "Q?", "recording_id": "rec-router-1"},
        )
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        data = res.json()
        self.assertEqual(data["answer"], "Generated even if DB fails.")
        self.assertFalse(data["history_saved"])
        self.assertIsNotNone(data["history_error"])

    def test_missing_recording_and_invalid_ids(self):
        missing = self.client.get("/api/rag/history/nonexistent-recording-id")
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)

        missing_clear = self.client.delete("/api/rag/history/recording/nonexistent-recording-id")
        self.assertEqual(missing_clear.status_code, status.HTTP_404_NOT_FOUND)

        bad_history = self.client.delete("/api/rag/history/invalid$id!")
        self.assertEqual(bad_history.status_code, status.HTTP_400_BAD_REQUEST)

        missing_history = self.client.delete("/api/rag/history/qa-doesnotexist")
        self.assertEqual(missing_history.status_code, status.HTTP_404_NOT_FOUND)


if __name__ == "__main__":
    unittest.main()
