import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app.main import app
from app.services import registry_service
from app.services.auth_service import init_auth_tables
from app.services.rag_service import apply_study_response_constraints, classify_study_instructions
from app.services.study_references_service import extract_reference_topic, retrieve_verified_references
from app.services.study_service import (
    _parse_or_recover_study_json,
    ask_study_assistant,
    clear_study_history,
    get_study_history,
    repair_corrupted_latex_text,
    sanitize_mermaid_code,
    sanitize_svg_markup,
)
from app.services.study_sources_service import (
    attach_session_source,
    delete_study_source,
    detach_session_source,
    ingest_pasted_study_note,
    ingest_study_file,
    list_session_sources,
    list_study_sources,
    replace_session_source,
    search_study_sources,
)
from app.services.url_providers import (
    AVAILABILITY_ACCESS_RESTRICTED,
    AccessRestrictedError,
    SourceMetadata,
    URLSourceResolver,
    extract_ted_talk_slug,
    fetch_ted_oembed_metadata,
)


def _create_minimal_pdf(text: str) -> bytes:
    """Creates a minimal valid single-page PDF containing the given plain ASCII text."""
    safe_text = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT\n/F1 12 Tf\n72 720 Td\n({safe_text}) Tj\nET\n"
    objects = [
        "1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        "2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            "3 0 obj\n<< /Type /Page /Parent 2 0 R /Resources << /Font << /F1 4 0 R >> >> "
            "/MediaBox [0 0 612 792] /Contents 5 0 R >>\nendobj\n"
        ),
        "4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}endstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj.encode("latin-1"))
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1")
    )
    return bytes(out)


class TestStudyModeUnitAndRouter(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "test_registry.sqlite3"
        self._orig_db_path = registry_service.DEFAULT_REGISTRY_DB_PATH
        registry_service.DEFAULT_REGISTRY_DB_PATH = self.db_path
        init_auth_tables(self.db_path)

    def tearDown(self):
        registry_service.DEFAULT_REGISTRY_DB_PATH = self._orig_db_path
        self._tmp.cleanup()

    def test_instruction_and_subject_detection(self):
        c1 = classify_study_instructions("Explain photosynthesis briefly.")
        self.assertEqual(c1["subject"], "biology")
        self.assertEqual(c1["length_mode"], "brief")
        self.assertFalse(c1["wants_diagram"])

        c2 = classify_study_instructions("Explain photosynthesis in detail with a diagram.")
        self.assertEqual(c2["subject"], "biology")
        self.assertEqual(c2["length_mode"], "detailed")
        self.assertTrue(c2["wants_diagram"])

        c3 = classify_study_instructions("State and prove Pythagoras theorem.")
        self.assertEqual(c3["subject"], "mathematics")
        self.assertTrue(c3["wants_proof"])
        self.assertTrue(c3["wants_diagram"])

        c4 = classify_study_instructions("Explain Newton's second law in two sentences.")
        self.assertEqual(c4["subject"], "physics_chemistry")
        self.assertEqual(c4["exact_sentences"], 2)
        self.assertFalse(c4["wants_diagram"])

        c5 = classify_study_instructions("Draw a flowchart for binary search.")
        self.assertEqual(c5["subject"], "computer_science")
        self.assertTrue(c5["wants_diagram"])
        self.assertEqual(c5["diagram_preference"], "mermaid")

        c6 = classify_study_instructions("Explain the working of a PLC with a block diagram.")
        self.assertEqual(c6["subject"], "engineering")
        self.assertTrue(c6["wants_diagram"])
        self.assertEqual(c6["diagram_preference"], "mermaid")

        c7 = classify_study_instructions("Give references for DNA replication.")
        self.assertEqual(c7["subject"], "biology")
        self.assertTrue(c7["wants_references"])

        c8 = classify_study_instructions("Summarize this uploaded PDF.")
        self.assertTrue(c8["wants_summary"])

        c9 = classify_study_instructions("Explain this topic using only my uploaded notes.")
        self.assertTrue(c9["notes_only"])

        c10 = classify_study_instructions("Give me five practice questions on probability.")
        self.assertEqual(c10["subject"], "mathematics")
        self.assertTrue(c10["wants_practice_questions"])
        self.assertEqual(c10["exact_questions"], 5)

        c11 = classify_study_instructions("Give only the definition of osmosis")
        self.assertEqual(c11["length_mode"], "definition_only")
        self.assertEqual(c11["format_mode"], "definition_only")

        c12 = classify_study_instructions("Explain photosynthesis for exams", explicit_subject="biology")
        self.assertEqual(c12["format_mode"], "exam")
        self.assertEqual(c12["subject"], "biology")

    def test_math_safe_sentence_enforcement(self):
        constraints = classify_study_instructions("Explain Newton's second law in two sentences.")
        sample = (
            "Newton's second law states that $F = m \\cdot a$, where net force equals mass times acceleration. "
            "With constant mass, acceleration of $9.8 m/s^2$ requires proportional force. "
            "This extra third sentence should be trimmed automatically."
        )
        enforced = apply_study_response_constraints(sample, constraints)
        self.assertIn("$F = m \\cdot a$", enforced)
        self.assertIn("$9.8 m/s^2$", enforced)
        self.assertNotIn("third sentence", enforced)

    def test_latex_json_escape_and_partial_recovery(self):
        # Simulate LLM returning single-escaped \frac and \binom inside JSON
        bad_json = '{"subject":"mathematics","answer":"Answer: $\\frac{\\binom{4}{2}}{\\binom{12}{2}}$"}'
        # Now simulate unescaped raw single backslashes in JSON string
        single_bs = '{"subject":"mathematics","answer":"Answer: $displaystyle \\frac{\\binom{4}{2}}{10}$"}'
        parsed = _parse_or_recover_study_json(single_bs, "general")
        fixed = repair_corrupted_latex_text(parsed["answer"])
        self.assertIn("\\frac", fixed)
        self.assertIn("\\binom", fixed)
        self.assertIn("\\displaystyle", fixed)

        # Over-escaped commands in math spans collapse cleanly to single backslash while keeping `\\ ` breaks
        over = repair_corrupted_latex_text(r"$\\frac{6}{36}$ and $\\binom{12}{2}$ and $\begin{matrix} a \\ b \end{matrix}$")
        self.assertEqual(over, r"$\frac{6}{36}$ and $\binom{12}{2}$ and $\begin{matrix} a \\ b \end{matrix}$")

        # Simulated truncated JSON mid-SVG must recover answer cleanly instead of dumping JSON
        trunc = '{"subject":"biology","answer":"Light reactions occur in thylakoids.","diagram":{"type":"svg","code":"<svg><rect '
        rec = _parse_or_recover_study_json(trunc, "biology")
        self.assertEqual(rec["answer"], "Light reactions occur in thylakoids.")

    def test_diagram_sanitization_blocks_xss_and_fixes_mermaid(self):
        raw_mermaid = (
            '```mermaid\nflowchart TD\nA[Start] --> B{\\"low <= high?\\"}\n'
            'B --> D[mid = (low + high) / 2]\n'
            'D --> E{arr["mid"] == target}\n'
            'click B "javascript:alert(1)"\n```'
        )
        clean_m = sanitize_mermaid_code(raw_mermaid)
        self.assertNotIn("javascript:", clean_m)
        self.assertNotIn("click ", clean_m)
        self.assertNotIn('\\"', clean_m)
        self.assertIn('B{"low <= high?"}', clean_m)
        self.assertIn('D["mid = (low + high) / 2"]', clean_m)
        self.assertIn("E{\"arr['mid'] == target\"}", clean_m)

        raw_svg = (
            '<svg onload="alert(1)"><script>alert(2)</script>'
            '<foreignObject><div>bad</div></foreignObject>'
            '<polygon points="10,90 90,90 10,10" stroke="#818cf8" fill="none"/>'
            '<text x="40" y="95" onclick="evil()">c</text></svg>'
        )
        clean_svg = sanitize_svg_markup(raw_svg)
        self.assertNotIn("<script", clean_svg)
        self.assertNotIn("foreignObject", clean_svg)
        self.assertNotIn("onload", clean_svg)
        self.assertNotIn("onclick", clean_svg)
        self.assertIn("polygon", clean_svg)
        self.assertIn("viewBox=", clean_svg)

    def test_pdf_and_pasted_note_storage_and_lexical_search(self):
        pdf_bytes = _create_minimal_pdf("Chlorophyll absorbs red and blue wavelengths during light reactions.")
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            pdf_meta = ingest_study_file(
                owner_user_id="user-study-1",
                filename="botany_lecture.pdf",
                raw_bytes=pdf_bytes,
                db_path=self.db_path,
            )
            note_meta = ingest_pasted_study_note(
                owner_user_id="user-study-1",
                title="Thermodynamics Quick Notes",
                content="# First Law\nEnergy cannot be created or destroyed in an isolated system.",
                db_path=self.db_path,
            )

        self.assertEqual(pdf_meta["source_type"], "pdf")
        self.assertEqual(pdf_meta["page_count"], 1)
        self.assertEqual(note_meta["source_type"], "pasted_note")

        sources_u1 = list_study_sources("user-study-1", db_path=self.db_path)
        sources_u2 = list_study_sources("user-study-2", db_path=self.db_path)
        self.assertEqual(len(sources_u1), 2)
        self.assertEqual(len(sources_u2), 0)

        hits = search_study_sources(
            owner_user_id="user-study-1",
            source_ids=[pdf_meta["source_id"]],
            query="chlorophyll light reactions",
            db_path=self.db_path,
        )
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["page_number"], 1)
        self.assertEqual(hits[0]["section_label"], "Page 1")

        # User 2 cannot search User 1's source
        hits_u2 = search_study_sources(
            owner_user_id="user-study-2",
            source_ids=[pdf_meta["source_id"]],
            query="chlorophyll",
            db_path=self.db_path,
        )
        self.assertEqual(hits_u2, [])

        self.assertFalse(delete_study_source(pdf_meta["source_id"], "user-study-2", db_path=self.db_path))
        self.assertTrue(delete_study_source(pdf_meta["source_id"], "user-study-1", db_path=self.db_path))

    def test_references_honest_unavailable_and_verified_success(self):
        topic = extract_reference_topic("Give references for DNA replication.")
        self.assertIn("DNA replication", topic)

        with patch("app.services.study_references_service._fetch_openlibrary_books", return_value=([], False)), \
             patch("app.services.study_references_service._fetch_crossref_papers", return_value=([], False)), \
             patch("app.services.study_references_service._fetch_wikipedia_educational", return_value=([], False)), \
             patch("app.services.study_references_service._fetch_verified_official_docs", return_value=[]):
            res_unavail = retrieve_verified_references("Give references for DNA replication.")
            self.assertEqual(res_unavail["status"], "unavailable")
            self.assertEqual(res_unavail["items"], [])
            self.assertIn("did not invent", res_unavail["message"])

        fake_book = [{"category": "book", "title": "Molecular Biology of the Cell", "authors": "Alberts", "publisher": "Garland", "year": 2015, "doi": None, "url": "https://openlibrary.org/works/OL1W", "source_api": "openlibrary"}]
        fake_paper = [{"category": "paper", "title": "Eukaryotic DNA Replication", "authors": "Bell S", "publisher": "Annual Reviews", "year": 2016, "doi": "10.1146/example", "url": "https://doi.org/10.1146/example", "source_api": "crossref"}]
        with patch("app.services.study_references_service._fetch_openlibrary_books", return_value=(fake_book, True)), \
             patch("app.services.study_references_service._fetch_crossref_papers", return_value=(fake_paper, True)), \
             patch("app.services.study_references_service._fetch_wikipedia_educational", return_value=([], True)), \
             patch("app.services.study_references_service._fetch_verified_official_docs", return_value=[]):
            res_ok = retrieve_verified_references("Give references for DNA replication.")
            self.assertEqual(res_ok["status"], "available")
            self.assertEqual(len(res_ok["items"]), 2)
            self.assertEqual(res_ok["items"][1]["doi"], "10.1146/example")

    def test_study_router_auth_and_sources_only_and_mocked_llm(self):
        client = TestClient(app)

        # Unauthenticated calls must return 401
        r_unauth = client.post("/api/study/ask", json={"query": "Explain photosynthesis briefly."})
        self.assertEqual(r_unauth.status_code, 401)

        signup = client.post(
            "/api/auth/signup",
            json={"name": "Student Tester", "email": "student1@example.com", "password": "StudyPass!2026Aa"},
        )
        self.assertEqual(signup.status_code, 201)
        headers = {"Authorization": f"Bearer {signup.json()['access_token']}"}

        # Upload minimal PDF via API
        pdf_bytes = _create_minimal_pdf("Gauss Law states electric flux equals enclosed charge divided by epsilon zero.")
        with patch.dict(os.environ, {"GEMINI_API_KEY": ""}, clear=False):
            up = client.post(
                "/api/study/sources/upload",
                files={"file": ("physics_notes.pdf", io.BytesIO(pdf_bytes), "application/pdf")},
                headers=headers,
            )
        self.assertEqual(up.status_code, 201)
        src_id = up.json()["source_id"]
        self.assertEqual(up.json()["page_count"], 1)

        # Strict notes-only without selected sources refuses safely
        strict_empty = client.post(
            "/api/study/ask",
            json={"query": "Explain this topic using only my uploaded notes.", "source_mode": "sources_only"},
            headers=headers,
        )
        self.assertEqual(strict_empty.status_code, 200)
        self.assertFalse(strict_empty.json()["origin_breakdown"]["used_general_knowledge"])
        self.assertIn("No uploaded study files", strict_empty.json()["answer"])

        # Mock Groq completion returning diagram + grounded source citation
        mock_completion = MagicMock()
        mock_completion.choices = [
            MagicMock(
                message=MagicMock(
                    content=json.dumps({
                        "subject": "computer_science",
                        "answer": "Binary search repeatedly halves a sorted array until the target is located or the interval empties.",
                        "used_source_indices": [1],
                        "abstain_sources": False,
                        "used_general_knowledge": False,
                        "diagram": {
                            "type": "mermaid",
                            "title": "Binary Search Flowchart",
                            "code": "flowchart TD\nA[Start] --> B{low <= high}\nB -->|Yes| C[Check arr[mid]]",
                            "caption": "Iterative binary search control flow",
                        },
                    })
                )
            )
        ]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = mock_completion

        with patch("app.services.study_service.get_groq_client", return_value=mock_client):
            ask_res = client.post(
                "/api/study/ask",
                json={
                    "query": "Draw a flowchart for binary search.",
                    "subject": "computer_science",
                    "source_ids": [src_id],
                    "source_mode": "auto",
                },
                headers=headers,
            )

        self.assertEqual(ask_res.status_code, 200)
        body = ask_res.json()
        self.assertEqual(body["diagram"]["type"], "mermaid")
        self.assertIn('B{"low <= high"}', body["diagram"]["code"])
        self.assertIn('C["Check arr[mid]"]', body["diagram"]["code"])
        self.assertEqual(len(body["source_citations"]), 1)
        self.assertEqual(body["source_citations"][0]["page_number"], 1)

        hist = client.get("/api/study/history", headers=headers)
        self.assertEqual(hist.status_code, 200)
        self.assertGreaterEqual(hist.json()["total"], 2)

        clr = client.delete("/api/study/history", headers=headers)
        self.assertEqual(clr.status_code, 200)
        self.assertEqual(get_study_history(signup.json()["user"]["id"], db_path=self.db_path)["total"], 0)

        clear_study_history(signup.json()["user"]["id"], db_path=self.db_path)

    def test_ted_restriction_and_study_session_video_timestamps(self):
        self.assertEqual(
            extract_ted_talk_slug("https://www.ted.com/talks/sir_ken_robinson_do_schools_kill_creativity"),
            "sir_ken_robinson_do_schools_kill_creativity",
        )
        fake_ted_resp = MagicMock(status_code=200)
        fake_ted_resp.json.return_value = {
            "title": "Do schools kill creativity?",
            "author_name": "Sir Ken Robinson",
            "thumbnail_url": "https://pi.tedcdn.com/example.jpg",
            "html": '<iframe src="https://embed.ted.com/talks/sir_ken_robinson_do_schools_kill_creativity"></iframe>',
        }
        with patch("app.services.url_providers.httpx.Client") as mock_http:
            mock_http.return_value.__enter__.return_value.get.return_value = fake_ted_resp
            meta = fetch_ted_oembed_metadata("https://www.ted.com/talks/sir_ken_robinson_do_schools_kill_creativity")
        self.assertIsNotNone(meta)
        self.assertTrue(meta.playable)
        self.assertEqual(meta.embed_url, "https://embed.ted.com/talks/sir_ken_robinson_do_schools_kill_creativity")
        self.assertEqual(meta.availability, AVAILABILITY_ACCESS_RESTRICTED)

        # Verify timestamp & MCQ instruction extraction
        c_ts = classify_study_instructions("What did the instructor explain at 01:30?")
        self.assertIn(90.0, c_ts["requested_timestamps"])
        c_mcq = classify_study_instructions("Give me five MCQs from this lecture.")
        self.assertTrue(c_mcq["wants_mcqs"])
        self.assertEqual(c_mcq["exact_questions"], 5)
        self.assertTrue(c_mcq["wants_video_overview"])

        client = TestClient(app)
        sr = client.post(
            "/api/auth/signup",
            json={"name": "Video Student", "email": "vid_student@example.com", "password": "VidPass!2026Aa"},
        )
        self.assertEqual(sr.status_code, 201)
        headers = {"Authorization": f"Bearer {sr.json()['access_token']}"}
        uid = sr.json()["user"]["id"]

        # Create a TED embed_only waiting_for_transcript recording via /media/url
        with patch("app.services.url_providers.fetch_ted_oembed_metadata", return_value=meta):
            ted_res = client.post(
                "/media/url",
                json={"url": "https://www.ted.com/talks/sir_ken_robinson_do_schools_kill_creativity", "embed_only": True},
                headers=headers,
            )
        self.assertEqual(ted_res.status_code, 202)
        ted_data = ted_res.json()
        self.assertEqual(ted_data["status"], "waiting_for_transcript")
        self.assertEqual(ted_data["processing_stage"], "requires_user_transcript")
        rec_id = ted_data["recording_id"]

        # Attach & detach & replace session source cleanly
        att = client.post(
            "/api/study/session/sources",
            json={"source_kind": "recording", "ref_id": rec_id},
            headers=headers,
        )
        self.assertEqual(att.status_code, 201)
        listed = client.get("/api/study/session/sources", headers=headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["recording_ids"], [rec_id])

        # Verify timestamp retrieval pulls exact transcript chunk for 01:30
        fake_chunks = [
            {"chunk_id": f"{rec_id}_0", "recording_id": rec_id, "chunk_index": 0, "start": 0.0, "end": 40.0, "text": "Intro remarks."},
            {"chunk_id": f"{rec_id}_1", "recording_id": rec_id, "chunk_index": 1, "start": 80.0, "end": 120.0, "text": "At ninety seconds the speaker discusses stack LIFO operations."},
        ]
        mock_completion = MagicMock()
        mock_completion.choices = [
            MagicMock(
                message=MagicMock(
                    content=json.dumps({
                        "subject": "computer_science",
                        "answer": "### From Your Study Materials\nAt 01:30 [Source 1], the speaker discusses stack LIFO operations.",
                        "used_source_indices": [1],
                        "abstain_sources": False,
                        "used_general_knowledge": False,
                        "diagram": {"type": "none"},
                    })
                )
            )
        ]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = mock_completion

        with patch("app.services.study_service.get_recording_transcript_chunks", return_value=fake_chunks), \
             patch("app.services.study_service.search_transcript_chunks", return_value=[]), \
             patch("app.services.study_service.get_groq_client", return_value=mock_client):
            q_res = client.post(
                "/api/study/ask",
                json={"query": "What did the instructor explain at 01:30?", "recording_ids": [rec_id]},
                headers=headers,
            )
        self.assertEqual(q_res.status_code, 200)
        cits = q_res.json()["source_citations"]
        self.assertEqual(len(cits), 1)
        self.assertEqual(cits[0]["start"], 80.0)
        self.assertIn("stack LIFO", q_res.json()["answer"])

        det = client.delete(f"/api/study/session/sources/recording/{rec_id}", headers=headers)
        self.assertEqual(det.status_code, 200)
        self.assertTrue(det.json()["detached"])

    def test_failed_url_preservation_transcript_dedupe_and_unavailable_guard(self):
        from app.api.media import handle_url_ingestion_fallback
        from app.services.media_service import (
            find_recording_by_source_url,
            get_recording_meta,
            sanitize_error_message,
            upsert_recording_meta,
        )
        from app.services.url_providers import AVAILABILITY_SUPPORTED

        # Regression: 'restricted' contains substring 'ted' and must never trigger TED licensing error for YouTube
        yt_msg = sanitize_error_message("This youtube video is private, restricted, or requires account authorization.")
        self.assertNotIn("TED Talk", yt_msg)
        ted_msg = sanitize_error_message("TED Talk ingestion is restricted by licensing terms.")
        self.assertIn("TED Talk", ted_msg)

        client = TestClient(app)
        sr = client.post(
            "/api/auth/signup",
            json={"name": "Fallback Student", "email": "fallback_student@example.com", "password": "FallPass!2026Aa"},
        )
        self.assertEqual(sr.status_code, 201)
        uid = sr.json()["user"]["id"]
        headers = {"Authorization": f"Bearer {sr.json()['access_token']}"}

        rec_id = "rec-yt-fallback-01"
        watch_url = "https://www.youtube.com/watch?v=tqQ5fTamIN4"
        upsert_recording_meta(
            recording_id=rec_id,
            original_filename=watch_url,
            saved_filename=f"{rec_id}.media",
            media_type="audio",
            status="processing",
            processing_stage="downloading_media",
            source_url=watch_url,
            platform="youtube",
            owner_user_id=uid,
        )

        official = SourceMetadata(
            url=watch_url,
            provider="youtube_oembed",
            platform="youtube",
            availability=AVAILABILITY_SUPPORTED,
            title="L1. Introduction to Stack and Queue",
            thumbnail_url="https://i.ytimg.com/vi/tqQ5fTamIN4/hqdefault.jpg",
            uploader="take U forward",
            media_type="video",
        )
        with patch("app.services.url_providers.fetch_official_youtube_metadata", return_value=official):
            preserved = handle_url_ingestion_fallback(
                rec_id,
                watch_url,
                AccessRestrictedError("This youtube video is private, restricted, or requires account authorization."),
            )
        self.assertTrue(preserved)
        meta = get_recording_meta(rec_id)
        self.assertEqual(meta["status"], "waiting_for_transcript")
        self.assertEqual(meta["processing_stage"], "requires_user_transcript")
        self.assertEqual(meta["original_filename"], "L1. Introduction to Stack and Queue")
        self.assertEqual(meta["source_url"], watch_url)
        self.assertEqual(meta["platform"], "youtube")

        # Unavailable transcript guard: attaching un-transcribed recording to Study Mode does not invent citations
        q_blocked = client.post(
            "/api/study/ask",
            json={"query": "Summarize this lecture briefly.", "recording_ids": [rec_id]},
            headers=headers,
        )
        self.assertEqual(q_blocked.status_code, 200)
        jb = q_blocked.json()
        self.assertIn("Transcript Required", jb["answer"])
        self.assertFalse(jb["origin_breakdown"]["used_sources"])
        self.assertEqual(jb["source_citations"], [])

        # Canonical URL matching across youtu.be and youtube.com/watch prevents duplicates during transcript import
        matched = find_recording_by_source_url(
            "https://youtu.be/tqQ5fTamIN4",
            statuses=("failed", "waiting_for_transcript"),
            owner_user_id=uid,
        )
        self.assertIsNotNone(matched)
        self.assertEqual(matched["recording_id"], rec_id)

    def test_rate_limit_classification_backoff_and_context_budget(self):
        import httpx as real_httpx
        from groq import APIStatusError, AuthenticationError, RateLimitError
        from app.services.study_service import (
            STUDY_MAX_SOURCE_CHARS,
            STUDY_SYSTEM_PROMPT,
            StudyAssistantError,
            _analyze_groq_error,
            _budget_study_sources,
            reset_study_rate_limit_guards,
        )

        reset_study_rate_limit_guards()

        # 1. Verify prompt compaction and source budget keeps TPM requests safe
        self.assertLess(len(STUDY_SYSTEM_PROMPT), 2500)
        large_sources = [
            {"title": f"Doc {i}", "section_label": f"Page {i}", "source_type": "pdf", "text": "alpha beta " * 140}
            for i in range(12)
        ]
        budgeted = _budget_study_sources(large_sources, max_chunks=6)
        self.assertLessEqual(len(budgeted), 6)
        self.assertLessEqual(sum(len(s["text"]) for s in budgeted), STUDY_MAX_SOURCE_CHARS)

        req = real_httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")

        def _make_resp(code, hdrs, msg, err_code="rate_limit_exceeded"):
            body = {"error": {"message": msg, "type": "requests", "code": err_code}}
            return real_httpx.Response(code, headers=hdrs, json=body, request=req), body

        # 2. Temporary TPM 429 vs Daily RPD exhaustion vs Billing vs Auth vs Outage classification
        r_tpm, b_tpm = _make_resp(
            429,
            {"retry-after": "2", "x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "0"},
            "Rate limit reached for model openai/gpt-oss-20b on tokens per minute (TPM). Try again in 2s.",
        )
        d_tpm = _analyze_groq_error(RateLimitError("429 TPM", response=r_tpm, body=b_tpm))
        self.assertEqual(d_tpm["category"], "temporary_tpm_rate_limit")
        self.assertTrue(d_tpm["retryable"])
        self.assertEqual(d_tpm["retry_after_seconds"], 2.0)

        r_rpd, b_rpd = _make_resp(
            429,
            {
                "x-ratelimit-limit-requests": "100",
                "x-ratelimit-remaining-requests": "0",
                "x-ratelimit-reset-requests": "20h0m0s",
            },
            "Rate limit reached on requests per day (RPD): Limit 100, Used 100.",
        )
        d_rpd = _analyze_groq_error(RateLimitError("429 RPD", response=r_rpd, body=b_rpd))
        self.assertEqual(d_rpd["category"], "daily_quota_exhausted")
        self.assertFalse(d_rpd["retryable"])
        self.assertIn("20h0m0s", d_rpd["user_message"])

        r_auth, b_auth = _make_resp(401, {}, "Invalid API Key gsk_secret123456", err_code="invalid_api_key")
        d_auth = _analyze_groq_error(AuthenticationError("401", response=r_auth, body=b_auth))
        self.assertEqual(d_auth["category"], "invalid_api_key")
        self.assertEqual(d_auth["client_status"], 503)  # must not send 401 to frontend auth interceptor
        self.assertNotIn("gsk_secret123456", d_auth["safe_message"])

        r_bill, b_bill = _make_resp(402, {}, "Insufficient quota billing balance exceeded.", err_code="insufficient_quota")
        d_bill = _analyze_groq_error(APIStatusError("402", response=r_bill, body=b_bill))
        self.assertEqual(d_bill["category"], "billing_quota_exhausted")
        self.assertFalse(d_bill["retryable"])
        self.assertEqual(d_bill["client_status"], 402)

        client = TestClient(app)
        sr = client.post(
            "/api/auth/signup",
            json={"name": "RL Student", "email": "rl_student@example.com", "password": "RatePass!2026Aa"},
        )
        self.assertEqual(sr.status_code, 201)
        headers = {"Authorization": f"Bearer {sr.json()['access_token']}"}

        # 3. Controlled exponential backoff honoring Retry-After succeeds after transient 429
        ok_comp = MagicMock()
        ok_comp.choices = [
            MagicMock(
                message=MagicMock(
                    content=json.dumps({
                        "subject": "general",
                        "answer": "Backoff recovered.",
                        "used_source_indices": [],
                        "abstain_sources": False,
                        "used_general_knowledge": True,
                        "diagram": {"type": "none"},
                    })
                )
            )
        ]
        transient_err = RateLimitError("429 TPM", response=r_tpm, body=b_tpm)
        mock_groq = MagicMock()
        mock_groq.chat.completions.create.side_effect = [transient_err, ok_comp]

        with patch("app.services.study_service.get_groq_client", return_value=mock_groq), \
             patch("app.services.study_service.time.sleep") as mock_sleep:
            res_ok = client.post(
                "/api/study/ask",
                json={"query": "Explain Newton's first law briefly."},
                headers=headers,
            )
        self.assertEqual(res_ok.status_code, 200)
        self.assertIn("Backoff recovered", res_ok.json()["answer"])
        self.assertEqual(mock_groq.chat.completions.create.call_count, 2)
        self.assertGreaterEqual(mock_sleep.call_args[0][0], 2.0)

        # 4. Daily quota exhaustion fails fast (single API attempt, returns HTTP 429 + clear message)
        reset_study_rate_limit_guards()
        mock_daily = MagicMock()
        mock_daily.chat.completions.create.side_effect = RateLimitError("429 RPD", response=r_rpd, body=b_rpd)
        with patch("app.services.study_service.get_groq_client", return_value=mock_daily), \
             patch("app.services.study_service.time.sleep") as mock_sleep2:
            res_daily = client.post(
                "/api/study/ask",
                json={"query": "What is entropy?"},
                headers=headers,
            )
        self.assertEqual(res_daily.status_code, 429)
        self.assertIn("Daily AI Study Tutor request quota", res_daily.json()["detail"])
        self.assertEqual(mock_daily.chat.completions.create.call_count, 1)
        mock_sleep2.assert_not_called()

        # 5. Auth error returns HTTP 503 with key configuration message (does not return 401)
        reset_study_rate_limit_guards()
        mock_auth = MagicMock()
        mock_auth.chat.completions.create.side_effect = AuthenticationError("401", response=r_auth, body=b_auth)
        with patch("app.services.study_service.get_groq_client", return_value=mock_auth):
            res_auth = client.post(
                "/api/study/ask",
                json={"query": "Define momentum."},
                headers=headers,
            )
        self.assertEqual(res_auth.status_code, 503)
        self.assertIn("GROQ_API_KEY", res_auth.json()["detail"])


if __name__ == "__main__":
    unittest.main()
