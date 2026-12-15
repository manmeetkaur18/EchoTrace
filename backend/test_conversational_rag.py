import json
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
from app.services import media_service, qa_history_service, rag_service

EVIDENCE_CHUNKS = [
    {
        "chunk_id": "rec-nutr_v1_000000",
        "recording_id": "rec-nutr",
        "chunk_index": 0,
        "start": 10.0,
        "end": 42.0,
        "text": (
            "Nutrition plays a vital role in skin health because vitamins, minerals, "
            "and antioxidants protect collagen and support barrier function. For example, "
            "vitamin C in citrus supports collagen repair while omega-3 fatty acids calm inflammation."
        ),
        "distance": 0.14,
    },
    {
        "chunk_id": "rec-nutr_v1_000001",
        "recording_id": "rec-nutr",
        "chunk_index": 1,
        "start": 42.0,
        "end": 75.0,
        "text": (
            "Eating colorful vegetables daily and limiting processed sugar helps keep skin resilient "
            "and reduces oxidative stress over time."
        ),
        "distance": 0.19,
    },
]


class TestConversationalFollowupsAndAdaptiveRAG(unittest.TestCase):
    """Covers follow-up intent classification, adaptive response formats, history scoping, and all 7 prompt test cases."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="echotrace_conv_rag_")
        self.db_path = Path(self.tmp_dir) / "registry.sqlite3"
        media_service.init_recordings_table(self.db_path)
        qa_history_service.init_qa_history_table(self.db_path)

        self.user_a = {"id": "usr-conv-a", "name": "Alice", "email": "alice@example.com", "created_at": 100.0}
        self.user_b = {"id": "usr-conv-b", "name": "Bob", "email": "bob@example.com", "created_at": 100.0}
        self.current_user = self.user_a

        for rid, owner in (("rec-nutr", "usr-conv-a"), ("rec-fresh", "usr-conv-a"), ("rec-bob", "usr-conv-b")):
            media_service.upsert_recording_meta(
                recording_id=rid,
                original_filename=f"{rid}.mp4",
                media_type="video",
                status="ready",
                owner_user_id=owner,
                db_path=self.db_path,
            )

        app.dependency_overrides[get_current_user] = lambda: self.current_user
        self.patchers = [
            patch("app.services.registry_service.DEFAULT_REGISTRY_DB_PATH", self.db_path),
            patch("app.dependencies.auth.get_recording_meta", side_effect=lambda rid: media_service.get_recording_meta(rid, db_path=self.db_path)),
        ]
        for p in self.patchers:
            p.start()
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        for p in reversed(self.patchers):
            p.stop()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_intent_and_style_classification(self):
        """Distinguishes follow-up modifiers from standalone topic questions and detects length/format constraints."""
        followups = [
            ("Explain briefly in 2 sentences.", True, "brief", "prose", 2, None, False, False),
            ("Make it shorter.", True, "brief", "prose", None, None, False, False),
            ("Now explain in detail with examples.", True, "detailed", "prose", None, None, False, True),
            ("Make it simpler.", True, "normal", "prose", None, None, True, False),
            ("Give me the answer in simple English.", True, "normal", "prose", None, None, True, False),
            ("Give me 3 bullet points.", True, "normal", "bullets", None, 3, False, False),
            ("Explain step by step.", True, "normal", "steps", None, None, False, False),
            ("One line only.", True, "one_line", "prose", 1, None, False, False),
            ("Summarize the above.", True, "brief", "prose", None, None, False, False),
            ("Just give me the answer.", True, "normal", "direct", None, None, False, False),
        ]
        for text, exp_fu, exp_len, exp_fmt, exp_s, exp_b, exp_simple, exp_ex in followups:
            with self.subTest(query=text):
                info = rag_service.classify_query_intent_and_style(text)
                self.assertEqual(info["is_followup"], exp_fu)
                self.assertEqual(info["length_mode"], exp_len)
                self.assertEqual(info["format_mode"], exp_fmt)
                self.assertEqual(info["exact_sentences"], exp_s)
                self.assertEqual(info["exact_bullets"], exp_b)
                self.assertEqual(info["simple_language"], exp_simple)
                self.assertEqual(info["wants_examples"], exp_ex)

        # New questions (including ones with style directives) must remain non-followups
        new_questions = [
            ("What is the main topic discussed?", False),
            ("How does the sun rise?", False),
            ("Explain skin nutrition briefly in 2 sentences.", False),
            ("What did the speaker say immediately after explaining vitamin C?", False),
        ]
        for text, exp_fu in new_questions:
            with self.subTest(query=text):
                self.assertEqual(rag_service.classify_query_intent_and_style(text)["is_followup"], exp_fu)

    @patch("app.services.rag_service.get_groq_client")
    @patch("app.services.rag_service.expand_with_adjacent_chunks", side_effect=lambda chunks, **kw: chunks)
    @patch("app.services.rag_service.search_transcript_chunks")
    def test_end_to_end_seven_conversational_test_cases(self, mock_search, mock_expand, mock_groq):
        """Runs all 7 prompt test cases: initial Q -> 2 sentences -> detailed examples -> simpler -> 3 bullets -> unsupported -> no-history."""
        mock_search.return_value = EVIDENCE_CHUNKS

        def _groq_reply(payload):
            c = MagicMock()
            c.message.content = json.dumps(payload)
            r = MagicMock()
            r.choices = [c]
            return r

        mock_groq.return_value.chat.completions.create.side_effect = [
            # Test 1: initial question
            _groq_reply({
                "answer": (
                    "Nutrition plays an important role in skin health because vitamins, minerals, and antioxidants "
                    "support skin function and reduce oxidative stress. A balanced diet with vegetables and healthy fats protects collagen."
                ),
                "used_source_indices": [1, 2],
                "abstain": False,
            }),
            # Test 2: "Explain briefly in 2 sentences." (LLM returns 3 sentences -> trimmed cleanly to 2!)
            _groq_reply({
                "answer": (
                    "Nutrition supports skin health by providing vitamins, minerals, and antioxidants that help maintain healthy skin. "
                    "A balanced diet with vegetables also lowers oxidative stress. "
                    "Third extra sentence that should be trimmed."
                ),
                "used_source_indices": [1, 2],
                "abstain": False,
            }),
            # Test 3: "Now explain in detail with examples."
            _groq_reply({
                "answer": (
                    "Good nutrition directly supports skin barrier strength and collagen production. For example, citrus fruits provide "
                    "vitamin C to aid collagen repair, while omega-3 fatty acids help calm skin inflammation. Adding colorful vegetables "
                    "and cutting back on processed sugar reduces oxidative stress."
                ),
                "used_source_indices": [1, 2],
                "abstain": False,
            }),
            # Test 4: "Make it simpler."
            _groq_reply({
                "answer": "Healthy foods give your skin vitamins and nutrients that keep it strong. Eating vegetables and less sugar helps protect your skin every day.",
                "used_source_indices": [1, 2],
                "abstain": False,
            }),
            # Test 5: "Give me 3 bullet points." (LLM outputs 4 -> enforced cleanly to 3!)
            _groq_reply({
                "answer": (
                    "- Vitamins, minerals, and antioxidants protect skin collagen.\n"
                    "- Citrus vitamin C and omega-3s support repair and calm inflammation.\n"
                    "- Eating colorful vegetables while limiting sugar cuts oxidative stress.\n"
                    "- Fourth extra bullet point to trim."
                ),
                "used_source_indices": [1, 2],
                "abstain": False,
            }),
            # Test 6: "How does the sun rise?" -> unrelated -> abstain
            _groq_reply({
                "answer": "Not discussed in transcript.",
                "used_source_indices": [],
                "abstain": True,
            }),
        ]

        # Test 1: New recording question runs retrieval once
        t1 = self.client.post("/api/rag/ask", json={"query": "What is the main topic discussed?", "recording_id": "rec-nutr"})
        self.assertEqual(t1.status_code, status.HTTP_200_OK)
        self.assertTrue(t1.json()["has_evidence"])
        self.assertEqual(len(t1.json()["sources"]), 2)
        self.assertEqual(mock_search.call_count, 1)

        # Test 2: Follow-up "Explain briefly in 2 sentences." MUST NOT re-search ChromaDB and must enforce 2 sentences
        t2 = self.client.post("/api/rag/ask", json={"query": "Explain briefly in 2 sentences.", "recording_id": "rec-nutr"})
        self.assertEqual(t2.status_code, status.HTTP_200_OK)
        d2 = t2.json()
        self.assertTrue(d2["has_evidence"])
        self.assertEqual(len(d2["sources"]), 2)
        self.assertEqual(mock_search.call_count, 1)  # Still 1: no new transcript search!
        self.assertNotIn("Third extra sentence", d2["answer"])
        self.assertEqual(len(rag_service._split_sentences_safely(d2["answer"])), 2)

        # Test 3: "Now explain in detail with examples." uses cached recording evidence
        t3 = self.client.post("/api/rag/ask", json={"query": "Now explain in detail with examples.", "recording_id": "rec-nutr"})
        self.assertEqual(t3.status_code, status.HTTP_200_OK)
        self.assertTrue(t3.json()["has_evidence"])
        self.assertIn("citrus fruits", t3.json()["answer"])
        self.assertEqual(mock_search.call_count, 1)
        rewrite_prompt_t3 = mock_groq.return_value.chat.completions.create.call_args_list[2].kwargs["messages"][1]["content"]
        self.assertIn("Previous Answer:", rewrite_prompt_t3)
        self.assertIn("citrus", rewrite_prompt_t3)

        # Test 4: "Make it simpler."
        t4 = self.client.post("/api/rag/ask", json={"query": "Make it simpler.", "recording_id": "rec-nutr"})
        self.assertEqual(t4.status_code, status.HTTP_200_OK)
        self.assertTrue(t4.json()["has_evidence"])
        self.assertEqual(mock_search.call_count, 1)

        # Test 5: "Give me 3 bullet points."
        t5 = self.client.post("/api/rag/ask", json={"query": "Give me 3 bullet points.", "recording_id": "rec-nutr"})
        self.assertEqual(t5.status_code, status.HTTP_200_OK)
        bullets = [ln for ln in t5.json()["answer"].splitlines() if ln.startswith("- ")]
        self.assertEqual(len(bullets), 3)
        self.assertEqual(mock_search.call_count, 1)

        # Test 6: "How does the sun rise?" runs retrieval again and rejects unsupported question
        t6 = self.client.post("/api/rag/ask", json={"query": "How does the sun rise?", "recording_id": "rec-nutr"})
        self.assertEqual(t6.status_code, status.HTTP_200_OK)
        self.assertFalse(t6.json()["has_evidence"])
        self.assertEqual(t6.json()["answer"], rag_service.FALLBACK_ANSWER)
        self.assertEqual(mock_search.call_count, 2)

        # Test 7: New recording with no previous answer + "Make it shorter" clarifies instead of returning unsupported-evidence
        t7 = self.client.post("/api/rag/ask", json={"query": "Make it shorter", "recording_id": "rec-fresh"})
        self.assertEqual(t7.status_code, status.HTTP_200_OK)
        d7 = t7.json()
        self.assertFalse(d7["has_evidence"])
        self.assertNotEqual(d7["answer"], rag_service.FALLBACK_ANSWER)
        self.assertIn("Which topic or question", d7["answer"])
        self.assertEqual(mock_search.call_count, 2)  # No search call
        self.assertEqual(mock_groq.return_value.chat.completions.create.call_count, 6)  # No wasted LLM call

    def test_followup_history_never_leaks_across_users_or_recordings(self):
        """Follow-ups on rec-fresh or another user's recording cannot read Alice's rec-nutr history."""
        qa_history_service.save_qa_entry(
            recording_id="rec-nutr",
            question="Secret Alice Q",
            answer="Secret Alice Answer about skin health.",
            evidence=EVIDENCE_CHUNKS,
            has_evidence=True,
            owner_user_id=self.user_a["id"],
            db_path=self.db_path,
        )

        # Bob asks a follow-up on his recording (no history for Bob yet)
        self.current_user = self.user_b
        bob_res = self.client.post("/api/rag/ask", json={"query": "Make it shorter", "recording_id": "rec-bob"})
        self.assertEqual(bob_res.status_code, status.HTTP_200_OK)
        self.assertIn("Which topic or question", bob_res.json()["answer"])

        # Bob tries accessing Alice's recording directly -> 403 Forbidden
        forbid = self.client.post("/api/rag/ask", json={"query": "Make it shorter", "recording_id": "rec-nutr"})
        self.assertEqual(forbid.status_code, status.HTTP_403_FORBIDDEN)


if __name__ == "__main__":
    unittest.main(verbosity=2)
