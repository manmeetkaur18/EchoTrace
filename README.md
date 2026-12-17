# EchoTrace

### AI-Powered Searchable Recording & Student Learning Platform

EchoTrace is an AI-powered platform that turns video and audio recordings into searchable transcripts and evidence-grounded Q&A, paired with a dedicated **Study Mode** workspace for students. Users can upload long-form media files, import supported media or transcript sources, search across transcripts using semantic embeddings, ask natural-language questions with clickable timestamp citations, and study academic subjects with adaptive explanations, math equations, diagrams, practice questions, and verified references.

---

## Live Deployment

- **Frontend:** https://echo-trace-liart.vercel.app/
- **Backend API:** https://echotrace-backend-kxm6.onrender.com

---

## Key Features

### 1. Video & Audio Uploads
- Direct browser uploads and chunked (`16 MB` slice) streaming uploads supporting `.mp4`, `.mov`, `.mkv`, `.webm`, `.avi`, `.m4v`, `.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, and `.aac`.
- Configurable size and duration limits via environment variables (defaulting to `1024 MB` upload size and `10,800` seconds / 3 hours maximum duration).
- Background FFmpeg audio extraction/normalization with persistent job tracking (`queued`, `downloading`, `extracting_audio`, `transcribing`, `indexing`, `completed`, `waiting_for_transcript`, `failed`) so page refreshes retain processing progress.

### 2. Supported Media URL Imports & YouTube Transcript Learning
- Preview URL metadata (`POST /media/url/preview`) and queue asynchronous background imports (`POST /media/url`, returning HTTP `202`).
- Direct media URL downloads (`.mp4`, `.webm`, `.mp3`, `.wav`, `.m4a`, `.ogg`, `.flac`, `.aac`), HLS/DASH stream manifests (`.m3u8`, `.mpd`), podcast RSS feeds, and public `yt-dlp`-supported sources (such as Vimeo, Dailymotion, Twitch, Loom, SoundCloud, and Internet Archive).
- **YouTube Support:**
  - Normalizes `youtube.com/watch`, `youtu.be/`, `youtube.com/shorts/`, `youtube.com/live/`, and `youtube.com/embed/` URLs.
  - Provides IFrame embedded video playback in the workspace and Study Mode without requiring server-side video downloads.
  - Supports authorized creator/editor caption retrieval via Google OAuth (`GET /api/auth/youtube/authorize` + `captions` API) and optional server-side caption fetching via Supadata (`SUPADATA_API_KEY`, defaulting to native caption mode to protect free-tier credits).
  - When YouTube or licensed hosts (such as TED Talks) restrict automated server downloads or captions are unavailable, recordings preserve metadata and embedded playback in `waiting_for_transcript` state so users can import `.srt`, `.vtt`, `.txt`, `.json` files or paste transcript text (`POST /media/transcript`).

### 3. AI Transcription, Indexing & Evidence-Grounded Search
- Speech-to-text transcription powered by Groq (`whisper-large-v3`), with automatic audio segmentation for recordings exceeding single-request audio size limits.
- Timestamped chunking and isolated per-recording semantic indexing in **ChromaDB** (`echotrace_chunks` with staged/versioned ingestion tracked in SQLite).
- Semantic search across one or all user-owned recordings (`POST /api/rag/search`) and **Ask AI** (`POST /api/rag/ask`) with sequential adjacent-chunk expansion, conversational follow-up handling, and clickable timestamp evidence citations.

### 4. Student Study Mode (`/study`)
- Dedicated student workspace (`POST /api/study/ask`) usable standalone for general academic study or grounded in attached learning sources:
  - Uploaded `.pdf`, `.txt`, and `.md` study documents (`25 MB` max, indexed in isolated `echotrace_study_chunks` with page/section citations).
  - Pasted study notes (`POST /api/study/sources/note`).
  - Owned EchoTrace recordings, including YouTube/TED/URL recordings with imported transcripts, with clickable timestamp citations (`[Source N]` + `MM:SS–MM:SS`).
- Subject-aware support across **Mathematics**, **Biology**, **Computer Science**, **Engineering**, **Physics & Chemistry**, and **General Studies** (auto-detected or manually selected).
- **Adaptive Answer Length & Formatting:** Recognizes natural-language constraints (`"explain briefly"`, `"in 2 sentences"`, `"definition only"`, `"explain in detail"`, `"step by step"`, `"bullet points"`, `"for exams"`, and follow-up modifications).
- **Mathematics & Equations:** LaTeX rendering via `remark-math`, `rehype-katex`, and KaTeX for definitions, formulas, theorems, proofs, and step-by-step derivations.
- **Interactive Diagrams & Flowcharts:** Renders sanitized inline SVG educational schematics (e.g., biology structures/processes) and Mermaid v11 flowcharts/system diagrams (e.g., algorithms and engineering blocks) with zoom, reset, source toggle, and copy controls.
- **Study Notes, MCQs & Verified Academic References:** Generates structured study notes and N-question/MCQ sets, and retrieves real references on request via Crossref, Open Library, Wikipedia, and live-verified official documentation URLs—reporting `unavailable` honestly rather than fabricating papers, authors, or DOIs.
- **Evidence Isolation:** Keeps uploaded/transcript-based facts, general academic knowledge, and external references explicitly separated (`origin_breakdown`) and rejects unsupported claims in `sources_only` mode.

### 5. Recording History, Q&A History & User Authentication
- Account signup, login, logout, profile updates, password change, active session revocation (`POST /api/auth/logout-other-sessions`), and email-based password reset via Resend or SMTP.
- Passwords hashed with **Argon2id**; private recordings, transcripts, study materials, and conversation histories strictly scoped per authenticated user (`owner_user_id`).
- Responsive React UI with collapsible mobile navigation drawer, stacked workspace panels on mobile viewports, and side-by-side desktop layouts for playback/transcript and explanation/diagram views.

---

## AI Provider Configuration

EchoTrace splits AI workloads across **Groq** (primary transcription and LLM reasoning) and **Google Gemini** (semantic embeddings + optional Study Mode fallback), keeping all API keys strictly on the FastAPI backend.

| Workload | Primary Provider | Model | Optional Secondary Fallback |
|---|---|---|---|
| Audio Transcription | Groq | `whisper-large-v3` | — |
| Transcript & Study Embeddings | Google Gemini | `gemini-embedding-2` (768d) | — |
| Recording Search & Ask AI (`/api/rag/ask`) | Groq | `openai/gpt-oss-20b` | — |
| Student Study Mode (`/api/study/ask`) | Groq | `openai/gpt-oss-20b` | Google Gemini (`gemini-3.1-flash-lite`, configurable via `GEMINI_STUDY_MODEL`) |

### How Quota & Rate-Limit Handling Works
1. **Accurate Groq Error Classification (`study_service.py`):**
   - Strips URLs (such as Groq's promotional `https://console.groq.com/settings/billing` link inside `429` payloads) before keyword checks and never classifies HTTP `429` as a billing error.
   - Separates daily token exhaustion (`TPD` / `"tokens per day"`), daily request exhaustion (`RPD` / `"requests per day"` / `x-ratelimit-remaining-requests: 0`), oversized per-minute payloads (`413` / `TPM` cap), concurrent limits, temporary per-minute `TPM`/`RPM` rate limits, genuine HTTP `402` billing/account limits, invalid keys (`401` → surfaced to the client as `503` so auth tokens aren't cleared), and malformed requests (`400`/`422`).
2. **Bounded Retries & Anti-Duplication:**
   - Groq SDK built-in hidden retries are disabled in Study Mode (`max_retries=0`) in favor of one deterministic retry loop (`STUDY_MAX_RETRIES=2`) that respects HTTP `Retry-After` headers when `<= 15s`.
   - Daily `TPD`/`RPD` exhaustion fails fast without useless retries, and a per-user in-flight guard blocks duplicate concurrent requests from rapid double-clicks.
3. **Optional Single-Attempt Gemini Fallback (`study_service.py`):**
   - Enabled automatically when `GEMINI_API_KEY` is configured on the backend.
   - Activates **only** on eligible Groq quota, billing, oversized-`TPM`, outage (`5xx`/timeout), or exhausted rate-limit errors—and **never** falls back on `401 invalid_api_key` or `400/422 malformed_request` errors.
   - Executes at most one Gemini request per turn (`25s` bounded client timeout) and uses a short in-memory cooldown (`25s`) after Groq daily/billing exhaustion to route immediate follow-ups directly to Gemini without hammering Groq.
   - Logs which provider and model served each request while scrubbing any key patterns (`[REDACTED_KEY]`). If both providers fail, returns an explicit combined availability error without leaking credentials.

---

## Technology Stack

| Category | Technologies |
|---|---|
| Frontend | React 18, Vite 6, React Router DOM 7, Lucide React |
| Math, Diagrams & Markdown | `react-markdown`, `remark-math`, `remark-gfm`, `rehype-katex`, `katex`, `mermaid` |
| Backend | Python 3.11+, FastAPI, Uvicorn, Pydantic v2 |
| AI / LLM & Speech | Groq (`whisper-large-v3`, `openai/gpt-oss-20b`), Google GenAI (`gemini-embedding-2`, optional `gemini-3.1-flash-lite`) |
| Media & Document Processing | FFmpeg (`imageio-ffmpeg` fallback + system `ffmpeg`), `yt-dlp`, `yt-dlp-ejs`, `pypdf` |
| Storage & Vector Search | SQLite (`registry.sqlite3` with durable job queue), ChromaDB |
| Security & Email | `argon2-cffi`, HTTP Bearer sessions, Resend API / SMTP |
| Deployment | Vercel (Frontend), Render (Backend Docker / Python + Persistent Disk) |

---

## Repository Structure

```text
EchoTrace/
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── media.py            # Upload, URL preview/import, transcript import, streaming & jobs
│   │   ├── dependencies/
│   │   │   └── auth.py             # Bearer token auth & recording ownership guards
│   │   ├── routers/
│   │   │   ├── auth.py             # Signup, login, sessions, password reset, YouTube OAuth
│   │   │   ├── public.py           # Public overview endpoint
│   │   │   ├── rag.py              # Recording Ask AI, semantic search & Q&A history
│   │   │   └── study.py            # Study Mode ask, history, files, notes & session sources
│   │   ├── services/
│   │   │   ├── audio_service.py
│   │   │   ├── auth_service.py
│   │   │   ├── chunking_service.py
│   │   │   ├── email_service.py
│   │   │   ├── embedding_service.py
│   │   │   ├── job_queue_service.py
│   │   │   ├── media_service.py
│   │   │   ├── pipeline_service.py
│   │   │   ├── qa_history_service.py
│   │   │   ├── rag_service.py
│   │   │   ├── registry_service.py
│   │   │   ├── retrieval_service.py
│   │   │   ├── study_references_service.py
│   │   │   ├── study_service.py
│   │   │   ├── study_sources_service.py
│   │   │   ├── supadata_service.py
│   │   │   ├── transcript_import_service.py
│   │   │   ├── transcription_service.py
│   │   │   ├── url_ingestion_service.py
│   │   │   ├── url_providers.py
│   │   │   ├── vector_store_service.py
│   │   │   └── youtube_oauth_service.py
│   │   ├── main.py                 # FastAPI app, CORS, health check & embedded worker lifespan
│   │   └── worker.py               # Durable SQLite background worker loop
│   ├── Dockerfile
│   ├── .env.example
│   ├── requirements.txt
│   └── test_*.py                   # Backend unittest suite
├── frontend/
│   ├── src/
│   │   ├── components/             # Sidebar, Header, UploadDialog, MediaPlayer, DiagramPanel, etc.
│   │   ├── contexts/               # ToastContext
│   │   ├── pages/                  # Dashboard, Recordings, RecordingWorkspace, Search, StudyMode, Settings, Auth
│   │   ├── styles/
│   │   ├── utils/
│   │   ├── api.js
│   │   ├── App.jsx
│   │   ├── index.css
│   │   └── main.jsx
│   ├── .env.example
│   ├── package.json
│   └── vite.config.js              # Runs on port 5174 and proxies /api, /media, /health to :8000
└── README.md
```

---

## Installation & Local Setup

### Prerequisites
- Python 3.10+ (Docker uses Python 3.11)
- Node.js & npm
- FFmpeg (`ffmpeg` / `ffprobe` on `PATH`, plus Node.js runtime if using `yt-dlp` extraction)

### 1. Clone the Repository
```bash
git clone https://github.com/manmeetkaur18/EchoTrace.git
cd EchoTrace
```

### 2. Backend Setup
```bash
cd backend
python -m venv .venv
```

Activate the virtual environment:
- **Windows (PowerShell):**
  ```powershell
  .\.venv\Scripts\Activate.ps1
  ```
- **macOS / Linux:**
  ```bash
  source .venv/bin/activate
  ```

Install dependencies and configure environment variables:
```bash
pip install -r requirements.txt
cp .env.example .env
```

Start the FastAPI backend (the embedded SQLite job worker starts automatically with the app):
```bash
uvicorn app.main:app --reload
```

- **Backend API:** `http://127.0.0.1:8000`
- **API Docs (Swagger):** `http://127.0.0.1:8000/docs`
- **Health Check:** `http://127.0.0.1:8000/health`

### 3. Frontend Setup
In another terminal:
```bash
cd frontend
npm install
npm run dev
```

- **Frontend URL:** `http://localhost:5174` (Vite is configured with `strictPort: true` and proxies `/api`, `/media`, and `/health` to `http://127.0.0.1:8000`).

### 4. Running Verification Checks
- **Backend tests:**
  ```bash
  cd backend
  python -m unittest discover -s . -p "test_*.py" -v
  ```
- **Frontend production build:**
  ```bash
  cd frontend
  npm run build
  ```

---

## Environment Variables

Copy `backend/.env.example` and `frontend/.env.example` to `.env` / `.env.development` as needed. **Never expose API keys in `frontend/` or `VITE_*` variables, and never commit `.env` files.**

### Backend (`backend/.env` / Render Environment)

| Variable | Purpose | Default / Example |
|---|---|---|
| `GROQ_API_KEY` | Primary AI key (Whisper transcription, Ask AI, Study Mode) | Required |
| `GEMINI_API_KEY` | Gemini embeddings (`gemini-embedding-2`) and optional Study Mode fallback | Required for embeddings / fallback |
| `GEMINI_STUDY_MODEL` | Optional override for Study Mode fallback Gemini model | `gemini-3.1-flash-lite` |
| `ECHOTRACE_ENV` / `ENVIRONMENT` | Environment mode (`development` or `production`) | `development` (`production` on Render) |
| `ECHOTRACE_DATA_DIR` | Persistent root directory (`registry.sqlite3`, `chroma/`, `uploads/`, `processed/`) | `./data` (`/var/data` on Render) |
| `FRONTEND_BASE_URL` | Frontend origin for password reset links & CORS | `http://localhost:5174` |
| `CORS_ALLOWED_ORIGINS` | Comma-separated allowed browser origins (never `*`) | `http://localhost:5174,http://127.0.0.1:5174` |
| `CORS_ALLOW_ORIGIN_REGEX` / `CORS_ALLOW_VERCEL_PREVIEWS` | Optional origin regex or Vercel preview toggle (`true`/`false`) | Unset / `false` |
| `COOKIE_SECURE` / `COOKIE_SAMESITE` | Cookie transport settings (`true` + `none` in cross-origin prod) | `false` / `lax` |
| `MAX_UPLOAD_SIZE_MB` | Maximum local file upload size (MB) | `1024` |
| `MAX_URL_DOWNLOAD_SIZE_MB` | Maximum URL download size (MB) | `600` |
| `MAX_VIDEO_DURATION_SECONDS` | Maximum accepted media duration in seconds | `10800` (3 hours) |
| `ECHOTRACE_ENABLE_EMBEDDED_WORKER` | Run durable background worker inside FastAPI lifespan | `true` |
| `YTDLP_METADATA_TIMEOUT_SECONDS` / `YTDLP_STALL_TIMEOUT_SECONDS` / `YTDLP_DOWNLOAD_TIMEOUT_SECONDS` | External download timeouts (seconds) | `25` / `120` / `3600` |
| `YOUTUBE_API_KEY` | Optional YouTube Data API v3 key for metadata duration/privacy checks | Optional |
| `GOOGLE_OAUTH_CLIENT_ID` / `GOOGLE_OAUTH_CLIENT_SECRET` / `GOOGLE_OAUTH_REDIRECT_URI` / `YOUTUBE_OAUTH_ACCESS_TOKEN` | Optional backend Google OAuth for creator-owned YouTube Captions API | Optional |
| `SUPADATA_API_KEY` / `SUPADATA_FREE_CREDIT_BUDGET` / `SUPADATA_ALLOW_AI_GENERATE` | Optional Supadata YouTube transcript retrieval (native captions first; AI gen off by default) | Optional / `100` / `false` |
| `YTDLP_COOKIES_FILE` | Optional server-side Netscape cookies path for `yt-dlp` | Optional |
| `RESEND_API_KEY` / `EMAIL_FROM` / `SMTP_*` | Transactional password reset email delivery | Optional |

### Frontend (`frontend/.env.development` / Vercel Environment)
```env
VITE_API_BASE_URL=http://localhost:8000
# Optional (also supported by src/api.js):
# VITE_API_URL=http://localhost:8000
# VITE_MAX_UPLOAD_SIZE_MB=1024
```
In Vercel production, set `VITE_API_BASE_URL=https://echotrace-backend-kxm6.onrender.com` (no trailing slash).

---

## Deployment

### Frontend – Vercel
1. Connect the repository to Vercel with Root Directory set to `frontend`.
2. Build Command: `npm run build` | Output Directory: `dist`.
3. Set `VITE_API_BASE_URL` to your Render backend URL and deploy.

### Backend – Render
1. Deploy from `backend` (using `backend/Dockerfile` with `ffmpeg` and `nodejs` preinstalled, or Python runtime starting `uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1`).
2. Attach a persistent disk (e.g., `/var/data`) and set `ECHOTRACE_DATA_DIR=/var/data` so SQLite, ChromaDB vectors, and uploaded/processed media survive redeploys.
3. Configure `FRONTEND_BASE_URL`, `CORS_ALLOWED_ORIGINS` (e.g., `https://echo-trace-liart.vercel.app`), `COOKIE_SECURE=true`, `COOKIE_SAMESITE=none`, `GROQ_API_KEY`, and `GEMINI_API_KEY`.

---

## Notes & Platform Limitations

- **Cloud IP Restrictions on YouTube / Licensed Sites:** YouTube and licensed publishers (such as TED Talks) frequently block automated downloads from cloud data-center IPs. EchoTrace never bypasses DRM or access controls; instead, it preserves metadata and embedded playback and allows authorized OAuth captions, optional Supadata captions, `.srt`/`.vtt`/`.txt`/`.json` imports, pasted transcripts, or direct media uploads.
- **Render Instance Resources:** Processing multi-hour videos (`up to 3 hours`) requires sufficient RAM, disk capacity, and persistent storage; free Render instances spin down on inactivity and lack durable storage unless a persistent disk is mounted.
- **External Provider Quotas:** Free-tier Groq (`RPD`/`TPM`/`TPD`) and Gemini limits apply; Study Mode includes secondary Gemini fallback when `GEMINI_API_KEY` is present, whereas Recording Ask AI and Whisper transcription depend directly on `GROQ_API_KEY`.

---

## Project Objective

EchoTrace aims to make long-form video/audio recordings and academic study materials easier to search, understand, and verify—combining reliable transcription, semantic retrieval, interactive study visuals, and transparent evidence grounding.

---

## Author

**Manmeet Kaur**
- GitHub: https://github.com/manmeetkaur18
