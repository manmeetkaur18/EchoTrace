"""
Verified academic reference retrieval service for EchoTrace Study Mode.

Queries external scholarly & educational APIs (Crossref for papers/DOIs,
Open Library for textbooks/books, Wikipedia API for educational overviews,
and live-verified canonical documentation links) strictly on the backend.

Never fabricates paper titles, authors, publication dates, DOIs, or URLs.
If external research fails or yields no verified entries, reports
`status = "unavailable"` honestly instead of inventing references.
"""

from concurrent.futures import ThreadPoolExecutor
import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

_USER_AGENT = "EchoTraceStudyMode/1.0 (https://github.com/manmeetkaur18/EchoTrace)"

_STOP_TOPIC_PHRASES = (
    r"\b(?:give|provide|find|list|recommend|suggest|show|include|cite|with)\b",
    r"\b(?:me|some|good|credible|academic|relevant|working)\b",
    r"\b(?:references?|citations?|sources?|bibliography|papers?|research\s+papers?|journal\s+articles?|books?|textbooks?|articles?|documentation|docs|links?|reading)\b",
    r"\b(?:for|on|about|regarding|to|learn|study|understand|explain|in\s+detail|briefly)\b",
)

# Canonical official documentation hubs verified live before returning
_OFFICIAL_DOC_CANDIDATES: List[Tuple[Tuple[str, ...], Dict[str, Any]]] = [
    (
        ("python", "pip", "asyncio", "typing", "fastapi"),
        {
            "category": "documentation",
            "title": "Python 3 Official Documentation",
            "authors": "Python Software Foundation",
            "publisher": "Python.org",
            "year": None,
            "doi": None,
            "url": "https://docs.python.org/3/",
            "source_api": "official_docs",
        },
    ),
    (
        ("javascript", "ecmascript", "html", "css", "web api", "fetch", "dom", "http"),
        {
            "category": "documentation",
            "title": "MDN Web Docs",
            "authors": "Mozilla Contributors",
            "publisher": "MDN",
            "year": None,
            "doi": None,
            "url": "https://developer.mozilla.org/en-US/",
            "source_api": "official_docs",
        },
    ),
    (
        ("react", "jsx", "hooks", "useeffect", "usestate"),
        {
            "category": "documentation",
            "title": "React Official Documentation",
            "authors": "React Team (Meta)",
            "publisher": "react.dev",
            "year": None,
            "doi": None,
            "url": "https://react.dev/learn",
            "source_api": "official_docs",
        },
    ),
    (
        ("c++", "cpp", "stl", "std::"),
        {
            "category": "documentation",
            "title": "C++ Standard Library Reference",
            "authors": "cppreference Contributors",
            "publisher": "cppreference.com",
            "year": None,
            "doi": None,
            "url": "https://en.cppreference.com/w/",
            "source_api": "official_docs",
        },
    ),
    (
        ("plc", "programmable logic controller", "ladder logic", "iec 61131", "automation", "scada"),
        {
            "category": "documentation",
            "title": "PLCopen — IEC 61131-3 Industrial Control Standards",
            "authors": "PLCopen Technical Committees",
            "publisher": "PLCopen",
            "year": None,
            "doi": None,
            "url": "https://plcopen.org/iec-61131-3",
            "source_api": "official_docs",
        },
    ),
    (
        ("dna", "rna", "photosynthesis", "cell", "mitosis", "meiosis", "biology", "genetics", "enzyme", "heart"),
        {
            "category": "documentation",
            "title": "Molecular Biology of the Cell (NCBI Bookshelf)",
            "authors": "Bruce Alberts et al.",
            "publisher": "National Center for Biotechnology Information (NCBI)",
            "year": 2002,
            "doi": None,
            "url": "https://www.ncbi.nlm.nih.gov/books/NBK21054/",
            "source_api": "official_docs",
        },
    ),
    (
        ("newton", "calculus", "probability", "pythagoras", "physics", "algebra", "thermodynamics", "trigonometry", "circuit"),
        {
            "category": "documentation",
            "title": "OpenStax Peer-Reviewed Open Textbooks",
            "authors": "OpenStax Faculty Authors",
            "publisher": "Rice University OpenStax",
            "year": None,
            "doi": None,
            "url": "https://openstax.org/subjects",
            "source_api": "official_docs",
        },
    ),
    (
        ("binary search", "algorithm", "sorting", "data structure", "tree", "graph", "complexity", "computer science", "operating system", "database"),
        {
            "category": "documentation",
            "title": "MIT OpenCourseWare — Electrical Engineering & Computer Science",
            "authors": "MIT Faculty",
            "publisher": "Massachusetts Institute of Technology",
            "year": None,
            "doi": None,
            "url": "https://ocw.mit.edu/search/?d=Electrical%20Engineering%20and%20Computer%20Science",
            "source_api": "official_docs",
        },
    ),
]


def extract_reference_topic(query: str) -> str:
    """Extracts the core academic topic cleanly from a reference request."""
    clean = (query or "").strip()
    for pat in _STOP_TOPIC_PHRASES:
        clean = re.sub(pat, " ", clean, flags=re.IGNORECASE)
    clean = re.sub(r"[?.!,;:]+", " ", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean if len(clean) >= 3 else (query or "").strip()[:100]


def _fetch_crossref_papers(topic: str, limit: int = 3) -> Tuple[List[Dict[str, Any]], bool]:
    """Queries Crossref REST API for verified peer-reviewed articles with DOIs."""
    try:
        with httpx.Client(trust_env=False, timeout=6.0) as client:
            resp = client.get(
                "https://api.crossref.org/works",
                params={"query": topic, "rows": limit + 2, "filter": "type:journal-article"},
                headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            )
        if resp.status_code != 200:
            return [], False
        items = (resp.json() or {}).get("message", {}).get("items", []) or []
        results: List[Dict[str, Any]] = []
        for item in items:
            raw_titles = item.get("title") or []
            title = str(raw_titles[0]).strip() if raw_titles else ""
            doi = str(item.get("DOI") or "").strip()
            if not title or not doi:
                continue

            raw_authors = item.get("author") or []
            author_names: List[str] = []
            for a in raw_authors[:3]:
                if not isinstance(a, dict):
                    continue
                given = str(a.get("given") or "").strip()
                family = str(a.get("family") or "").strip()
                full = f"{given} {family}".strip()
                if full:
                    author_names.append(full)
            if len(raw_authors) > 3 and author_names:
                authors_str = f"{', '.join(author_names)} et al."
            elif author_names:
                authors_str = ", ".join(author_names)
            else:
                authors_str = None

            year: Optional[int] = None
            for date_key in ("published-print", "published-online", "issued"):
                dp = (item.get(date_key) or {}).get("date-parts") or []
                if dp and isinstance(dp[0], list) and dp[0]:
                    try:
                        year = int(dp[0][0])
                        break
                    except (TypeError, ValueError):
                        pass

            journal = item.get("container-title") or []
            publisher = (
                str(journal[0]).strip()
                if journal
                else (str(item.get("publisher") or "").strip() or None)
            )
            results.append({
                "category": "paper",
                "title": re.sub(r"<[^>]+>", "", title),
                "authors": authors_str,
                "publisher": publisher,
                "year": year,
                "doi": doi,
                "url": f"https://doi.org/{doi}",
                "source_api": "crossref",
            })
            if len(results) >= limit:
                break
        return results, True
    except Exception as exc:
        logger.warning("Crossref reference lookup failed cleanly: %s", type(exc).__name__)
        return [], False


def _fetch_openlibrary_books(topic: str, limit: int = 2) -> Tuple[List[Dict[str, Any]], bool]:
    """Queries Open Library Search API for verified academic textbooks and books."""
    try:
        with httpx.Client(trust_env=False, timeout=6.0) as client:
            resp = client.get(
                "https://openlibrary.org/search.json",
                params={"q": topic, "limit": limit + 3},
                headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            )
        if resp.status_code != 200:
            return [], False
        docs = (resp.json() or {}).get("docs", []) or []
        results: List[Dict[str, Any]] = []
        seen_titles = set()
        for doc in docs:
            title = str(doc.get("title") or "").strip()
            key = str(doc.get("key") or "").strip()
            if not title or not key or title.lower() in seen_titles:
                continue
            seen_titles.add(title.lower())
            authors_list = [str(a).strip() for a in (doc.get("author_name") or [])[:3] if a]
            authors = ", ".join(authors_list) if authors_list else None
            pubs = [str(p).strip() for p in (doc.get("publisher") or [])[:1] if p]
            publisher = pubs[0] if pubs else "Open Library"
            raw_year = doc.get("first_publish_year")
            year = int(raw_year) if isinstance(raw_year, int) else None
            results.append({
                "category": "book",
                "title": title,
                "authors": authors,
                "publisher": publisher,
                "year": year,
                "doi": None,
                "url": f"https://openlibrary.org{key}",
                "source_api": "openlibrary",
            })
            if len(results) >= limit:
                break
        return results, True
    except Exception as exc:
        logger.warning("Open Library reference lookup failed cleanly: %s", type(exc).__name__)
        return [], False


def _fetch_wikipedia_educational(topic: str, limit: int = 2) -> Tuple[List[Dict[str, Any]], bool]:
    """Queries Wikipedia Search API for verified educational reference pages."""
    try:
        with httpx.Client(trust_env=False, timeout=5.0) as client:
            resp = client.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query",
                    "list": "search",
                    "srsearch": topic,
                    "srlimit": limit,
                    "format": "json",
                },
                headers={"User-Agent": _USER_AGENT, "Accept": "application/json"},
            )
        if resp.status_code != 200:
            return [], False
        entries = (resp.json() or {}).get("query", {}).get("search", []) or []
        results: List[Dict[str, Any]] = []
        for entry in entries[:limit]:
            title = str(entry.get("title") or "").strip()
            pageid = entry.get("pageid")
            if not title:
                continue
            slug = quote(title.replace(" ", "_"), safe="_()-")
            url = f"https://en.wikipedia.org/wiki/{slug}" if slug else f"https://en.wikipedia.org/?curid={pageid}"
            results.append({
                "category": "educational",
                "title": f"{title} — Wikipedia Encyclopedia",
                "authors": "Wikipedia Contributors",
                "publisher": "Wikimedia Foundation",
                "year": None,
                "doi": None,
                "url": url,
                "source_api": "wikipedia",
            })
        return results, True
    except Exception as exc:
        logger.warning("Wikipedia reference lookup failed cleanly: %s", type(exc).__name__)
        return [], False


def _fetch_verified_official_docs(topic: str) -> List[Dict[str, Any]]:
    """Matches subject-relevant official docs and verifies URL reachability live."""
    low = (topic or "").lower()
    matched: List[Dict[str, Any]] = []
    for keywords, meta in _OFFICIAL_DOC_CANDIDATES:
        if any(kw in low for kw in keywords):
            matched.append(dict(meta))
        if len(matched) >= 2:
            break

    if not matched:
        return []

    verified: List[Dict[str, Any]] = []
    try:
        with httpx.Client(trust_env=False, timeout=4.0, follow_redirects=True) as client:
            for item in matched:
                try:
                    resp = client.head(item["url"], headers={"User-Agent": _USER_AGENT})
                    if resp.status_code == 405:
                        resp = client.get(item["url"], headers={"User-Agent": _USER_AGENT})
                    if resp.status_code < 400:
                        verified.append(item)
                except Exception:
                    continue
    except Exception:
        return []
    return verified


def retrieve_verified_references(query: str, max_items: int = 7) -> Dict[str, Any]:
    """
    Retrieves real, live-verified references across books, academic papers,
    official documentation, and educational resources. Never invents references.
    """
    topic = extract_reference_topic(query)
    if not topic:
        return {
            "status": "unavailable",
            "topic": "",
            "message": "No academic topic was identified for reference retrieval.",
            "items": [],
        }

    with ThreadPoolExecutor(max_workers=4) as executor:
        f_books = executor.submit(_fetch_openlibrary_books, topic, 2)
        f_papers = executor.submit(_fetch_crossref_papers, topic, 3)
        f_edu = executor.submit(_fetch_wikipedia_educational, topic, 2)
        f_docs = executor.submit(_fetch_verified_official_docs, topic)

        books, books_ok = f_books.result()
        papers, papers_ok = f_papers.result()
        edu, edu_ok = f_edu.result()
        docs = f_docs.result()

    combined: List[Dict[str, Any]] = []
    seen_urls = set()
    for bucket in (books, papers, docs, edu):
        for item in bucket:
            url = item.get("url")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            combined.append(item)
            if len(combined) >= max_items:
                break
        if len(combined) >= max_items:
            break

    any_network_ok = books_ok or papers_ok or edu_ok or bool(docs)
    if not any_network_ok:
        return {
            "status": "unavailable",
            "topic": topic,
            "message": (
                "External research services could not be reached right now. "
                "EchoTrace did not invent any reference links, authors, or DOIs."
            ),
            "items": [],
        }

    if not combined:
        return {
            "status": "unavailable",
            "topic": topic,
            "message": f"No verified external books, papers, or documentation matched '{topic}'.",
            "items": [],
        }

    return {
        "status": "available",
        "topic": topic,
        "message": None,
        "items": combined,
    }
