from pathlib import Path
import sys
import unittest
from unittest.mock import patch

# Ensure 'backend' directory is in Python search path so 'app' imports cleanly
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi import HTTPException, status
from fastapi.testclient import TestClient

from app.dependencies.auth import get_current_user
from app.main import app

ENDPOINT = "/api/rag/ask"

# Reusable mock response fixtures
MOCK_EVIDENCE_RESPONSE = {
    "query": "What was discussed about the quarterly budget?",
    "answer": "The budget was approved with a 10% increase for research and development.",
    "has_evidence": True,
    "sources": [
        {
            "chunk_id": "rec-5aa51179_000000",
            "recording_id": "rec-5aa51179-2c02-4def-ab08-015caf455998",
            "chunk_index": 0,
            "start": 0.0,
            "end": 11.66,
            "timestamp_range": "00:00–00:11",
            "text": "The budget was approved with a 10% increase for research.",
            "distance": 0.35,
        },
        {
            "chunk_id": "rec-5aa51179_000001",
            "recording_id": "rec-5aa51179-2c02-4def-ab08-015caf455998",
            "chunk_index": 1,
            "start": 12.0,
            "end": 24.5,
            "timestamp_range": "00:12–00:24",
            "text": "Development initiatives will receive priority funding.",
            "distance": 0.42,
        },
    ],
}

MOCK_FALLBACK_RESPONSE = {
    "query": "What is the capital of Mars?",
    "answer": "I could not find sufficient evidence in the recording transcripts to answer your question.",
    "has_evidence": False,
    "sources": [],
}


class BaseRAGRouterTestCase(unittest.TestCase):
    """Base test case initializing the FastAPI TestClient with an authenticated test user."""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        super().setUp()
        self.test_user = {
            "id": "usr-rag-router-test",
            "name": "RAG Tester",
            "email": "rag@example.com",
            "created_at": 100.0,
        }
        app.dependency_overrides[get_current_user] = lambda: self.test_user

    def tearDown(self):
        app.dependency_overrides.clear()
        super().tearDown()


# =====================================================================
# 1. Validation Test Cases
# =====================================================================
class TestRAGRouterValidation(BaseRAGRouterTestCase):
    """Verifies input validation on POST /api/rag/ask."""

    def test_missing_query_returns_422(self):
        """Missing 'query' field returns HTTP 422 Unprocessable Entity."""
        response = self.client.post(ENDPOINT, json={})
        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)

    def test_empty_and_whitespace_query_returns_422(self):
        """Empty or whitespace-only queries return HTTP 422."""
        invalid_queries = ["", "   ", "\t\n", "     "]
        for bad_query in invalid_queries:
            with self.subTest(query=repr(bad_query)):
                response = self.client.post(ENDPOINT, json={"query": bad_query})
                self.assertEqual(
                    response.status_code,
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

    def test_non_string_query_returns_422(self):
        """Non-string query values (int, bool, list, dict) return HTTP 422."""
        invalid_types = [12345, True, False, ["sample query"], {"text": "sample"}]
        for bad_val in invalid_types:
            with self.subTest(query=repr(bad_val)):
                response = self.client.post(ENDPOINT, json={"query": bad_val})
                self.assertEqual(
                    response.status_code,
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

    def test_invalid_top_k_values_return_422(self):
        """top_k values of 0, -1, True, and 'five' return HTTP 422."""
        invalid_top_k = [0, -1, True, "five"]
        for bad_top_k in invalid_top_k:
            with self.subTest(top_k=repr(bad_top_k)):
                response = self.client.post(
                    ENDPOINT,
                    json={"query": "valid query", "top_k": bad_top_k},
                )
                self.assertEqual(
                    response.status_code,
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

    def test_invalid_recording_id_returns_422(self):
        """Empty string or boolean recording_id return HTTP 422."""
        invalid_recording_ids = ["", "   ", True, False]
        for bad_rec_id in invalid_recording_ids:
            with self.subTest(recording_id=repr(bad_rec_id)):
                response = self.client.post(
                    ENDPOINT,
                    json={"query": "valid query", "recording_id": bad_rec_id},
                )
                self.assertEqual(
                    response.status_code,
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                )


# =====================================================================
# 2. Successful Responses Test Cases
# =====================================================================
class TestRAGRouterSuccess(BaseRAGRouterTestCase):
    """Verifies successful response handling and parameter propagation."""

    @patch("app.routers.rag.answer_query")
    def test_evidence_response_returns_200_and_serialized_sources(self, mock_answer):
        """Evidence-containing response returns HTTP 200 with correctly serialized sources."""
        mock_answer.return_value = MOCK_EVIDENCE_RESPONSE

        response = self.client.post(
            ENDPOINT,
            json={"query": "What was discussed about the quarterly budget?"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["query"], MOCK_EVIDENCE_RESPONSE["query"])
        self.assertEqual(data["answer"], MOCK_EVIDENCE_RESPONSE["answer"])
        self.assertTrue(data["has_evidence"])
        self.assertEqual(len(data["sources"]), 2)

        first_source = data["sources"][0]
        self.assertEqual(first_source["chunk_id"], "rec-5aa51179_000000")
        self.assertEqual(first_source["recording_id"], "rec-5aa51179-2c02-4def-ab08-015caf455998")
        self.assertEqual(first_source["chunk_index"], 0)
        self.assertEqual(first_source["start"], 0.0)
        self.assertEqual(first_source["end"], 11.66)
        self.assertEqual(first_source["timestamp_range"], "00:00–00:11")
        self.assertEqual(first_source["text"], "The budget was approved with a 10% increase for research.")
        self.assertEqual(first_source["distance"], 0.35)

    @patch("app.routers.rag.list_recordings_meta")
    @patch("app.routers.rag.answer_query")
    def test_default_parameters_passed_to_answer_query(self, mock_answer, mock_list_recs):
        """Verifies answer_query receives default recording_id=None, top_k=5, and user-scoped recording IDs."""
        mock_answer.return_value = MOCK_EVIDENCE_RESPONSE
        mock_list_recs.return_value = [{"recording_id": "rec-user-1"}]

        response = self.client.post(
            ENDPOINT,
            json={"query": "What was discussed about the quarterly budget?"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_answer.assert_called_once_with(
            query="What was discussed about the quarterly budget?",
            recording_id=None,
            top_k=5,
            allowed_recording_ids=["rec-user-1"],
        )

    @patch("app.routers.rag.require_owned_recording")
    @patch("app.routers.rag.save_qa_entry")
    @patch("app.routers.rag.answer_query")
    def test_custom_parameters_passed_to_answer_query(self, mock_answer, mock_save, mock_owned):
        """Verifies custom recording_id and top_k are passed correctly to answer_query."""
        mock_answer.return_value = MOCK_EVIDENCE_RESPONSE
        mock_owned.return_value = {
            "recording_id": "rec-5aa51179-2c02-4def-ab08-015caf455998",
            "owner_user_id": self.test_user["id"],
        }
        mock_save.return_value = {"id": "qa-test-1", "created_at": 1700000000.0}

        response = self.client.post(
            ENDPOINT,
            json={
                "query": "What was discussed?",
                "recording_id": "rec-5aa51179-2c02-4def-ab08-015caf455998",
                "top_k": 3,
            },
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        mock_answer.assert_called_once_with(
            query="What was discussed?",
            recording_id="rec-5aa51179-2c02-4def-ab08-015caf455998",
            top_k=3,
        )
        mock_save.assert_called_once()

    @patch("app.routers.rag.answer_query")
    def test_no_evidence_response_returns_200_and_empty_sources(self, mock_answer):
        """No-evidence response returns HTTP 200, has_evidence=False, and empty sources list."""
        mock_answer.return_value = MOCK_FALLBACK_RESPONSE

        response = self.client.post(
            ENDPOINT,
            json={"query": "What is the capital of Mars?"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        data = response.json()
        self.assertEqual(data["query"], MOCK_FALLBACK_RESPONSE["query"])
        self.assertEqual(data["answer"], MOCK_FALLBACK_RESPONSE["answer"])
        self.assertFalse(data["has_evidence"])
        self.assertEqual(data["sources"], [])


# =====================================================================
# 3. Error Handling Test Cases
# =====================================================================
class TestRAGRouterErrorHandling(BaseRAGRouterTestCase):
    """Verifies error handling, status code mapping, and exception sanitization."""

    @patch("app.routers.rag.answer_query")
    def test_value_error_from_answer_query_returns_422(self, mock_answer):
        """ValueError raised by answer_query returns HTTP 422 with validation detail."""
        mock_answer.side_effect = ValueError("Query must not be empty or whitespace-only.")

        response = self.client.post(
            ENDPOINT,
            json={"query": "valid query"},
        )

        self.assertEqual(response.status_code, status.HTTP_422_UNPROCESSABLE_ENTITY)
        data = response.json()
        self.assertIn("Query must not be empty or whitespace-only.", data["detail"])

    @patch("app.routers.rag.answer_query")
    def test_http_exception_retains_status_code_and_detail(self, mock_answer):
        """HTTPException raised by answer_query retains its original status code and detail."""
        mock_answer.side_effect = HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Recording not found.",
        )

        response = self.client.post(
            ENDPOINT,
            json={"query": "valid query"},
        )

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        data = response.json()
        self.assertEqual(data["detail"], "Recording not found.")

    @patch("app.routers.rag.answer_query")
    def test_runtime_error_returns_500_with_safe_generic_message(self, mock_answer):
        """RuntimeError from answer_query returns HTTP 500 with the safe generic error message."""
        mock_answer.side_effect = RuntimeError("Groq API connection timeout")

        response = self.client.post(
            ENDPOINT,
            json={"query": "valid query"},
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        data = response.json()
        self.assertEqual(
            data["detail"],
            "An unexpected error occurred while processing the RAG query. Please try again later.",
        )

    @patch("app.routers.rag.answer_query")
    def test_internal_exception_details_not_exposed_in_response(self, mock_answer):
        """Verifies sensitive internal exception messages and stack traces are not leaked."""
        sensitive_message = "CRITICAL: DATABASE_PASSWORD=secret_db_pass_123 failed on internal-db:5432"
        mock_answer.side_effect = Exception(sensitive_message)

        response = self.client.post(
            ENDPOINT,
            json={"query": "valid query"},
        )

        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
        self.assertNotIn("DATABASE_PASSWORD", response.text)
        self.assertNotIn("secret_db_pass_123", response.text)
        self.assertNotIn("internal-db:5432", response.text)
        self.assertEqual(
            response.json()["detail"],
            "An unexpected error occurred while processing the RAG query. Please try again later.",
        )


# =====================================================================
# 4. RAG Service Resilience Regression Tests
# =====================================================================
class TestRAGServiceResilience(unittest.TestCase):
    """Regression tests for RAG LLM formatting edge cases and ChromaDB client consistency."""

    @patch("app.services.rag_service.get_groq_client")
    @patch("app.services.rag_service.search_transcript_chunks")
    def test_markdown_fenced_json_is_parsed_cleanly(self, mock_search, mock_groq):
        """Markdown code fences around JSON output are stripped and parsed properly."""
        from app.services.rag_service import answer_query

        mock_search.return_value = [
            {
                "chunk_id": "rec1_000000",
                "recording_id": "rec1",
                "chunk_index": 0,
                "start": 0.0,
                "end": 10.0,
                "text": "The launch is scheduled for Tuesday.",
                "distance": 0.15,
            }
        ]
        mock_choice = unittest.mock.MagicMock()
        mock_choice.message.content = (
            '```json\n{"answer": "The launch is on Tuesday.", '
            '"used_source_indices": [1], "abstain": false}\n```'
        )
        mock_groq.return_value.chat.completions.create.return_value.choices = [mock_choice]

        res = answer_query("When is the launch?", recording_id="rec1", top_k=5)
        self.assertTrue(res["has_evidence"])
        self.assertEqual(res["answer"], "The launch is on Tuesday.")
        self.assertEqual(len(res["sources"]), 1)

    @patch("app.services.rag_service.get_groq_client")
    @patch("app.services.rag_service.search_transcript_chunks")
    def test_json_validate_failed_retries_without_response_format(self, mock_search, mock_groq):
        """Groq json_validate_failed error retries once without strict response_format."""
        from app.services.rag_service import answer_query

        mock_search.return_value = [
            {
                "chunk_id": "rec1_000000",
                "recording_id": "rec1",
                "chunk_index": 0,
                "start": 0.0,
                "end": 10.0,
                "text": "The launch is scheduled for Tuesday.",
                "distance": 0.15,
            }
        ]
        mock_choice = unittest.mock.MagicMock()
        mock_choice.message.content = (
            '{"answer": "The launch is on Tuesday.", "used_source_indices": [1], "abstain": false}'
        )
        mock_resp = unittest.mock.MagicMock()
        mock_resp.choices = [mock_choice]

        mock_groq.return_value.chat.completions.create.side_effect = [
            Exception("Error code: 400 - {'error': {'code': 'json_validate_failed'}}"),
            mock_resp,
        ]

        res = answer_query("When is the launch?", recording_id="rec1", top_k=5)
        self.assertTrue(res["has_evidence"])
        self.assertEqual(res["answer"], "The launch is on Tuesday.")
        self.assertEqual(mock_groq.return_value.chat.completions.create.call_count, 2)

    def test_format_rag_answer_normalizes_inline_lists(self):
        """Inline numbered/bulleted lists are split onto separate Markdown lines while preserving prose and code."""
        from app.services.rag_service import format_rag_answer

        inline_nums = "1. First key point. 2. Second key point. 3. Third key point. 4. Fourth key point."
        self.assertEqual(
            format_rag_answer(inline_nums),
            "1. First key point.\n2. Second key point.\n3. Third key point.\n4. Fourth key point.",
        )

        intro_plus_nums = "Key takeaways: 1. Keep expectations low. 2. Demand more from yourself."
        self.assertEqual(
            format_rag_answer(intro_plus_nums),
            "Key takeaways:\n\n1. Keep expectations low.\n2. Demand more from yourself.",
        )

        # Normal prose with numbers is left untouched
        prose = "In version 2.0, retention improved by 15%."
        self.assertEqual(format_rag_answer(prose), prose)

        # Fenced code blocks are preserved untouched
        code_ans = "Steps:\n\n```python\n# 1. Init. 2. Run.\nx = 1\n```"
        self.assertEqual(format_rag_answer(code_ans), code_ans)

    def test_format_rag_answer_handles_actual_and_literal_newlines_and_prose(self):
        """
        Tests all three cases:
        1. Actual newline characters between numbered list items.
        2. Literal '\\n' sequences between numbered list items.
        3. Normal paragraph text containing no line breaks.
        Also ensures code spans and Windows-style path tokens are not blindly replaced.
        """
        from app.services.rag_service import format_rag_answer

        # Case 1: Actual newline characters
        actual = "Here are the key takeaways:\n\n1. First point.\n2. Second point.\n3. Third point."
        self.assertEqual(format_rag_answer(actual), actual)

        # Case 2: Literal escaped \n sequences (from double-escaped LLM JSON)
        literal = r"Here are the key takeaways:\n\n1. First point.\n2. Second point.\n3. Third point."
        self.assertEqual(
            format_rag_answer(literal),
            "Here are the key takeaways:\n\n1. First point.\n2. Second point.\n3. Third point.",
        )
        # Idempotence check (no double-unescaping)
        self.assertEqual(format_rag_answer(format_rag_answer(literal)), actual)

        # Case 3: Normal paragraph text without line breaks
        paragraph = "The speaker explains why clear communication prevents bottlenecks across teams."
        self.assertEqual(format_rag_answer(paragraph), paragraph)

        # Guard: inline code and non-newline backslash paths are preserved
        with_code_and_path = r"Use `\n` to split lines and check C:\notes for details."
        self.assertEqual(format_rag_answer(with_code_and_path), with_code_and_path)

    @patch("app.routers.rag.save_qa_entry", return_value={"id": "qa-fmt-1", "created_at": 1700000000.0})
    @patch("app.routers.rag.require_owned_recording")
    @patch("app.services.rag_service.get_groq_client")
    @patch("app.services.rag_service.search_transcript_chunks")
    def test_rag_endpoint_normalizes_literal_newlines_and_preserves_evidence(self, mock_search, mock_groq, mock_owned, mock_save):
        """End-to-end /api/rag/ask unescapes literal \\n in answer while keeping exact source timestamps."""
        mock_owned.return_value = {"recording_id": "rec-fmt", "owner_user_id": "usr-fmt"}
        app.dependency_overrides[get_current_user] = lambda: {"id": "usr-fmt", "name": "Fmt", "email": "fmt@example.com", "created_at": 100.0}
        try:
            mock_search.return_value = [
                {
                    "chunk_id": "rec-fmt_000000",
                    "recording_id": "rec-fmt",
                    "chunk_index": 0,
                    "start": 12.5,
                    "end": 42.0,
                    "text": "First point discussed. Second point discussed.",
                    "distance": 0.18,
                }
            ]
            # LLM returns literal \\n\\n inside JSON string
            double_escaped_answer = r"Here are the key takeaways:\n\n1. First point.\n2. Second point."
            mock_choice = unittest.mock.MagicMock()
            mock_choice.message.content = (
                '{"answer": "' + double_escaped_answer.replace("\\", "\\\\") + '", '
                '"used_source_indices": [1], "abstain": false}'
            )
            mock_groq.return_value.chat.completions.create.return_value.choices = [mock_choice]

            client = TestClient(app)
            resp = client.post(ENDPOINT, json={"query": "What are the key points?", "recording_id": "rec-fmt"})
            self.assertEqual(resp.status_code, status.HTTP_200_OK)
            data = resp.json()

            self.assertEqual(
                data["answer"],
                "Here are the key takeaways:\n\n1. First point.\n2. Second point.",
            )
            self.assertTrue(data["has_evidence"])
            self.assertEqual(len(data["sources"]), 1)
            self.assertEqual(data["sources"][0]["start"], 12.5)
            self.assertEqual(data["sources"][0]["end"], 42.0)
            self.assertEqual(data["sources"][0]["timestamp_range"], "00:12–00:42")
        finally:
            app.dependency_overrides.clear()


# =====================================================================
# Main Test Runner
# =====================================================================
if __name__ == "__main__":
    unittest.main(verbosity=2)
