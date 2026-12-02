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

from app.services import rag_service, registry_service, retrieval_service


class FakeChromaCollection:
    """Minimal in-memory Chroma collection supporting exact/compound `where` filters."""

    def __init__(self, records):
        # records: list of (id, document, metadata)
        self.records = records

    def count(self):
        return len(self.records)

    @staticmethod
    def _matches_where(meta, where):
        if not where:
            return True
        if "$and" in where:
            return all(FakeChromaCollection._matches_where(meta, clause) for clause in where["$and"])
        return all(meta.get(k) == v for k, v in where.items())

    def get(self, where=None, include=None):
        ids, docs, metas = [], [], []
        for cid, doc, meta in self.records:
            if self._matches_where(meta, where):
                ids.append(cid)
                docs.append(doc)
                metas.append(dict(meta))
        return {"ids": ids, "documents": docs, "metadatas": metas}


class TestContextualAndSequentialRAG(unittest.TestCase):
    """Tests for adjacent-chunk context retrieval, version/recording isolation, and RAG prompting."""

    def setUp(self):
        self.tmp_dir = tempfile.mkdtemp(prefix="echotrace_seq_rag_")
        self.db_path = Path(self.tmp_dir) / "registry.sqlite3"
        registry_service.init_registry(self.db_path)

        # Register active versions for recording A (v2 active, v1 superseded) and B (v1 active)
        with registry_service.get_db_connection(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE;")
            conn.execute(
                "INSERT INTO recording_versions (recording_id, active_version, generation, created_at, updated_at) VALUES (?, ?, ?, ?, ?);",
                ("rec-A", "v2", 2, 100.0, 100.0),
            )
            conn.execute(
                "INSERT INTO recording_versions (recording_id, active_version, generation, created_at, updated_at) VALUES (?, ?, ?, ?, ?);",
                ("rec-B", "v1", 1, 100.0, 100.0),
            )
            conn.execute("COMMIT;")

        self.collection = FakeChromaCollection(
            [
                # Superseded v1 chunk inside rec-A — must NEVER be surfaced as neighbor
                (
                    "rec-A_v1_000003",
                    "OUTDATED V1 CONTENT: Do not trust this next step.",
                    {"recording_id": "rec-A", "version": "v1", "chunk_index": 3, "start": 60.0, "end": 90.0},
                ),
                # Active v2 timeline for rec-A
                (
                    "rec-A_v2_000000",
                    "Earlier we defined the baseline onboarding funnel metrics.",
                    {"recording_id": "rec-A", "version": "v2", "chunk_index": 0, "start": 0.0, "end": 22.0},
                ),
                (
                    "rec-A_v2_000001",
                    "Next, let us examine user retention cohorts before explaining compound activation.",
                    {"recording_id": "rec-A", "version": "v2", "chunk_index": 1, "start": 22.0, "end": 45.0},
                ),
                (
                    "rec-A_v2_000002",
                    "Here I explain the core concept of compound activation: every completed setup step increases Week-4 retention.",
                    {"recording_id": "rec-A", "version": "v2", "chunk_index": 2, "start": 45.0, "end": 75.0},
                ),
                (
                    "rec-A_v2_000003",
                    "Immediately after this concept, the speaker shows the pricing calculator example and cites a 24% conversion lift.",
                    {"recording_id": "rec-A", "version": "v2", "chunk_index": 3, "start": 75.0, "end": 108.0},
                ),
                (
                    "rec-A_v2_000004",
                    "Finally, the rollout schedule begins with mobile onboarding in Q3.",
                    {"recording_id": "rec-A", "version": "v2", "chunk_index": 4, "start": 108.0, "end": 135.0},
                ),
                # Separate recording rec-B with overlapping chunk indices
                (
                    "rec-B_v1_000003",
                    "In Recording B chunk 3, we discuss quarterly tax filings.",
                    {"recording_id": "rec-B", "version": "v1", "chunk_index": 3, "start": 50.0, "end": 80.0},
                ),
                (
                    "rec-B_v1_000005",
                    "In Recording B chunk 5, office lease renewal is finalized.",
                    {"recording_id": "rec-B", "version": "v1", "chunk_index": 5, "start": 110.0, "end": 140.0},
                ),
            ]
        )

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def _run_rag_with_mocks(self, query, semantic_hits, llm_payload, recording_id="rec-A", top_k=5):
        mock_choice = MagicMock()
        mock_choice.message.content = json.dumps(llm_payload)
        mock_resp = MagicMock()
        mock_resp.choices = [mock_choice]
        mock_groq_client = MagicMock()
        mock_groq_client.chat.completions.create.return_value = mock_resp

        orig_expand = retrieval_service.expand_with_adjacent_chunks

        def patched_expand(*args, **kwargs):
            kwargs["db_path"] = self.db_path
            kwargs["collection"] = self.collection
            return orig_expand(*args, **kwargs)

        with (
            patch("app.services.rag_service.search_transcript_chunks", return_value=semantic_hits) as mock_search,
            patch("app.services.rag_service.expand_with_adjacent_chunks", side_effect=patched_expand),
            patch("app.services.rag_service.get_groq_client", return_value=mock_groq_client),
        ):
            res = rag_service.answer_query(query=query, recording_id=recording_id, top_k=top_k)
            sent_messages = mock_groq_client.chat.completions.create.call_args.kwargs["messages"]
            return res, mock_search, sent_messages

    def test_1_single_chunk_factual_answer(self):
        hit = [
            {
                "chunk_id": "rec-A_v2_000004",
                "recording_id": "rec-A",
                "chunk_index": 4,
                "start": 108.0,
                "end": 135.0,
                "text": "Finally, the rollout schedule begins with mobile onboarding in Q3.",
                "distance": 0.14,
            }
        ]
        # Chunk 4 gets chunk 3 prepended chronologically -> chunk 4 is Source 2
        res, _, _ = self._run_rag_with_mocks(
            query="When does mobile onboarding rollout begin?",
            semantic_hits=hit,
            llm_payload={
                "answer": "Mobile onboarding rollout begins in Q3.",
                "used_source_indices": [2],
                "abstain": False,
            },
        )
        self.assertTrue(res["has_evidence"])
        self.assertEqual(len(res["sources"]), 1)
        self.assertEqual(res["sources"][0]["chunk_index"], 4)
        self.assertEqual(res["sources"][0]["timestamp_range"], "01:48–02:15")

    def test_2_question_requiring_two_adjacent_chunks(self):
        # Semantic search only matched chunk 2, while full answer spans chunk 2 and chunk 3
        hit = [
            {
                "chunk_id": "rec-A_v2_000002",
                "recording_id": "rec-A",
                "chunk_index": 2,
                "start": 45.0,
                "end": 75.0,
                "text": "Here I explain the core concept of compound activation: every completed setup step increases Week-4 retention.",
                "distance": 0.19,
            }
        ]
        res, _, sent_messages = self._run_rag_with_mocks(
            query="How does compound activation relate to the pricing example?",
            semantic_hits=hit,
            llm_payload={
                "answer": "Compound activation shows setup steps lift retention, followed by a pricing calculator example citing a 24% conversion lift.",
                "used_source_indices": [2, 3],
                "abstain": False,
            },
        )
        user_msg = sent_messages[1]["content"]
        # Chronological order: Chunk #1 (Source 1), Chunk #2 (Source 2), Chunk #3 (Source 3)
        self.assertLess(user_msg.index("Chunk #1"), user_msg.index("Chunk #2"))
        self.assertLess(user_msg.index("Chunk #2"), user_msg.index("Chunk #3"))
        self.assertEqual([s["chunk_index"] for s in res["sources"]], [2, 3])
        self.assertEqual(res["sources"][0]["timestamp_range"], "00:45–01:15")
        self.assertEqual(res["sources"][1]["timestamp_range"], "01:15–01:48")

    def test_3_immediately_after_explaining_X(self):
        hit = [
            {
                "chunk_id": "rec-A_v2_000002",
                "recording_id": "rec-A",
                "chunk_index": 2,
                "start": 45.0,
                "end": 75.0,
                "text": "Here I explain the core concept of compound activation: every completed setup step increases Week-4 retention.",
                "distance": 0.22,
            }
        ]
        res, mock_search, sent_messages = self._run_rag_with_mocks(
            query="What does the speaker say immediately after explaining compound activation?",
            semantic_hits=hit,
            llm_payload={
                "answer": "Immediately after explaining compound activation, the speaker shows the pricing calculator example and cites a 24% conversion lift.",
                "used_source_indices": [2, 3],
                "abstain": False,
            },
        )
        # Forward sequential intent expands top_k to >= 8 and retrieves +2 ahead (chunks 3 and 4)
        self.assertEqual(mock_search.call_args.kwargs["top_k"], 8)
        user_msg = sent_messages[1]["content"]
        self.assertIn("Chunk #3", user_msg)
        self.assertIn("Chunk #4", user_msg)
        self.assertIn("Adjacent chronological context", user_msg)
        self.assertNotIn("OUTDATED V1 CONTENT", user_msg)  # Version isolation check
        self.assertEqual([s["chunk_index"] for s in res["sources"]], [2, 3])

    def test_4_discussed_before_X(self):
        hit = [
            {
                "chunk_id": "rec-A_v2_000002",
                "recording_id": "rec-A",
                "chunk_index": 2,
                "start": 45.0,
                "end": 75.0,
                "text": "Here I explain the core concept of compound activation: every completed setup step increases Week-4 retention.",
                "distance": 0.21,
            }
        ]
        res, mock_search, sent_messages = self._run_rag_with_mocks(
            query="What did the speaker discuss before explaining compound activation?",
            semantic_hits=hit,
            llm_payload={
                "answer": "Before compound activation, the speaker defined baseline funnel metrics and examined user retention cohorts.",
                "used_source_indices": [1, 2],
                "abstain": False,
            },
        )
        self.assertEqual(mock_search.call_args.kwargs["top_k"], 8)
        user_msg = sent_messages[1]["content"]
        self.assertIn("Chunk #0", user_msg)
        self.assertIn("Chunk #1", user_msg)
        self.assertLess(user_msg.index("Chunk #0"), user_msg.index("Chunk #1"))
        self.assertEqual([s["chunk_index"] for s in res["sources"]], [0, 1])

    def test_5_genuinely_absent_answer_still_abstains(self):
        hit = [
            {
                "chunk_id": "rec-A_v2_000002",
                "recording_id": "rec-A",
                "chunk_index": 2,
                "start": 45.0,
                "end": 75.0,
                "text": "Here I explain the core concept of compound activation.",
                "distance": 0.35,
            }
        ]
        res, _, _ = self._run_rag_with_mocks(
            query="What does the speaker say immediately after explaining quantum cryptography?",
            semantic_hits=hit,
            llm_payload={
                "answer": "Not discussed in transcript.",
                "used_source_indices": [],
                "abstain": True,
            },
        )
        self.assertFalse(res["has_evidence"])
        self.assertEqual(res["answer"], rag_service.FALLBACK_ANSWER)
        self.assertEqual(res["sources"], [])

    def test_6_adjacent_chunks_never_cross_recording_boundaries(self):
        # Semantic anchor in rec-A chunk 4 (the end of rec-A) and rec-B chunk 5
        # Expanding rec-A chunk 4 +1 MUST NOT pull rec-B chunks into rec-A,
        # and expanding rec-B chunk 5 -2 MUST NOT pull rec-A chunk 3 or 4 into rec-B.
        expanded = retrieval_service.expand_with_adjacent_chunks(
            chunks=[
                {
                    "chunk_id": "rec-A_v2_000004",
                    "recording_id": "rec-A",
                    "chunk_index": 4,
                    "start": 108.0,
                    "end": 135.0,
                    "text": "Finally, the rollout schedule begins with mobile onboarding in Q3.",
                    "distance": 0.15,
                },
                {
                    "chunk_id": "rec-B_v1_000005",
                    "recording_id": "rec-B",
                    "chunk_index": 5,
                    "start": 110.0,
                    "end": 140.0,
                    "text": "In Recording B chunk 5, office lease renewal is finalized.",
                    "distance": 0.30,
                },
            ],
            before_window=2,
            after_window=2,
            anchor_limit=3,
            max_total_chunks=16,
            db_path=self.db_path,
            collection=self.collection,
        )
        rec_a_indices = [c["chunk_index"] for c in expanded if c["recording_id"] == "rec-A"]
        rec_b_indices = [c["chunk_index"] for c in expanded if c["recording_id"] == "rec-B"]
        # rec-A got chunks 2, 3, 4 (NOT chunk 5 from rec-B)
        self.assertEqual(rec_a_indices, [2, 3, 4])
        # rec-B got chunks 3, 5 (NOT chunk 4 from rec-A)
        self.assertEqual(rec_b_indices, [3, 5])

    def test_7_and_8_deduplication_version_isolation_and_timestamps(self):
        # Duplicate semantic hit + neighbor overlap must deduplicate without double counting
        expanded = retrieval_service.expand_with_adjacent_chunks(
            chunks=[
                {
                    "chunk_id": "rec-A_v2_000002",
                    "recording_id": "rec-A",
                    "chunk_index": 2,
                    "start": 45.0,
                    "end": 75.0,
                    "text": "Concept chunk.",
                    "distance": 0.18,
                },
                {
                    "chunk_id": "rec-A_v2_000003",
                    "recording_id": "rec-A",
                    "chunk_index": 3,
                    "start": 75.0,
                    "end": 108.0,
                    "text": "Next chunk.",
                    "distance": 0.25,
                },
            ],
            before_window=1,
            after_window=1,
            anchor_limit=3,
            max_total_chunks=12,
            db_path=self.db_path,
            collection=self.collection,
        )
        indices = [c["chunk_index"] for c in expanded]
        # Chunks 1, 2, 3, 4 strictly chronological & deduplicated; chunk 3 keeps active v2 text & timestamp
        self.assertEqual(indices, [1, 2, 3, 4])
        chunk3 = next(c for c in expanded if c["chunk_index"] == 3)
        self.assertEqual(chunk3["chunk_id"], "rec-A_v2_000003")
        self.assertEqual(chunk3["start"], 75.0)
        self.assertEqual(chunk3["end"], 108.0)
        self.assertNotIn("OUTDATED V1 CONTENT", chunk3["text"])


if __name__ == "__main__":
    unittest.main()
