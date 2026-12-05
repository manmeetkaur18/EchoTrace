# EchoTrace 
### AI-Powered Video Transcription, Search & Question Answering Platform

EchoTrace is an AI-powered platform that transforms video content into searchable, meaningful information. Users can upload video files or provide video URLs, generate transcripts, search through recorded content, and ask questions using an AI-powered assistant.

Instead of manually watching lengthy videos to find specific information, EchoTrace helps users extract important insights and retrieve relevant information through natural-language questions.

---

## 🌐 Live Demo

- **Frontend:** https://echo-trace-liart.vercel.app/
- **Backend:** https://echotrace-backend-kxm6.onrender.com

---

## Key Features

### 1. Video Upload & Import
- Upload video files directly.
- Import videos using supported video URLs.
- Validate video formats and duration.
- Display upload and processing progress.
- Support long-form video processing, with a target maximum duration of 3 hours.

### 2. AI-Powered Transcription
- Convert video audio into text.
- Generate readable transcripts.
- Organize transcript content for easier navigation.
- Preserve timestamps where supported.

### 3. Intelligent Search
- Search through processed recordings.
- Find relevant information without watching the entire video.
- Retrieve contextually relevant transcript sections.

### 4. AI-Powered Question Answering
- Ask natural-language questions about recordings.
- Generate answers using relevant transcript context.
- Provide evidence-grounded responses.
- Adapt answer length based on user instructions, such as brief answers, detailed explanations, or step-by-step responses.

### 5. Recording Management
- View previously processed recordings.
- Access individual recording workspaces.
- Review transcripts and saved questions.
- Manage recording history.

### 6. User Authentication
- User registration and login.
- Account-specific recording access.
- Password reset functionality.

### 7. Responsive Interface
- Modern dashboard.
- Recording workspace with video and transcript panels.
- Responsive layouts for desktop, tablet, and mobile.
- User-friendly navigation and upload experience.

---

## Technology Stack

| Category | Technologies |
|---|---|
| Frontend | React.js, Vite |
| Styling | Tailwind CSS, CSS |
| Backend | Python, FastAPI |
| API | REST APIs |
| AI / LLM | Large Language Models (LLMs) |
| Video Processing | FFmpeg, yt-dlp |
| Transcription | Speech-to-text processing |
| Search | Embeddings and vector-based retrieval |
| Vector Storage | ChromaDB (if enabled in the deployed implementation) |
| Database | SQLite (if used by the current backend) |
| Deployment | Vercel, Render |
| Version Control | Git, GitHub |

---

## System Architecture

EchoTrace follows a frontend-backend architecture.

```text
                 USER
                   |
                   v
          React + Vite Frontend
                   |
                   v
             FastAPI Backend
                   |
          +--------+---------+
          |                  |
          v                  v
     Video Import       Authentication
     & Upload           & User Management
          |
          v
     Audio Extraction
          |
          v
      Transcription
          |
          v
    Transcript Storage
          |
          v
    Embedding Generation
          |
          v
    Vector Retrieval
          |
          v
       LLM Processing
          |
          v
     AI-Generated Answers
          |
          v
       User Interface
```

---

## 📁 Project Structure

The following is a logical overview. Adjust directory names to match the actual repository.

```text
EchoTrace/
│
├── frontend/
│   ├── public/
│   ├── src/
│   │   ├── components/
│   │   ├── pages/
│   │   ├── services/
│   │   ├── hooks/
│   │   ├── assets/
│   │   ├── App.jsx
│   │   └── main.jsx
│   ├── package.json
│   └── vite.config.js
│
├── backend/
│   ├── app/
│   │   ├── routes/
│   │   ├── services/
│   │   ├── models/
│   │   └── main.py
│   ├── requirements.txt
│   └── ...
│
├── .gitignore
└── README.md
```

---

## ⚙️ Installation & Setup

### Prerequisites

Install the following before running the project:

- Node.js and npm
- Python 3.10+
- Git
- FFmpeg, if required by the video-processing pipeline

### 1. Clone the Repository

```bash
git clone https://github.com/manmeetkaur18/EchoTrace.git
```

```bash
cd EchoTrace
```

### 2. Set Up the Backend

```bash
cd backend
```

Create a virtual environment:

```bash
python -m venv venv
```

Activate it on Windows:

```bash
venv\Scripts\activate
```

Install dependencies:

```bash
pip install -r requirements.txt
```

Start the FastAPI server:

```bash
uvicorn app.main:app --reload
```

Backend API:

```text
http://127.0.0.1:8000
```

API documentation:

```text
http://127.0.0.1:8000/docs
```

### 3. Set Up the Frontend

Open another terminal:

```bash
cd frontend
```

Install dependencies:

```bash
npm install
```

Start the development server:

```bash
npm run dev
```

Frontend:

```text
http://localhost:5173
```

---

## Environment Variables

Create the appropriate `.env` files in the frontend and backend directories.

Configure the variables according to the names used in your actual application.

Typical configuration may include:

### Frontend

```env
VITE_API_URL=http://127.0.0.1:8000
```

### Backend

```env
FRONTEND_BASE_URL=http://localhost:5173
ECHOTRACE_DATA_DIR=./data
```

Depending on enabled features, the backend may also require:

- LLM provider API key
- Transcription service credentials
- Email provider credentials
- Database configuration

**Important:** Never commit `.env` files, passwords, API keys, or other private credentials to GitHub.

---

## How EchoTrace Works

1. **Input:** The user uploads a video or submits a supported video URL.
2. **Validation:** The backend validates the input and checks processing requirements.
3. **Audio Extraction:** Audio is extracted from the video where required.
4. **Transcription:** Speech-to-text processing converts spoken content into text.
5. **Storage:** Transcript data is saved for future retrieval.
6. **Indexing:** Relevant transcript content is prepared for semantic search.
7. **Question Processing:** The user submits a natural-language question.
8. **Context Retrieval:** Relevant transcript sections are retrieved.
9. **LLM Response:** The language model generates an answer using the retrieved context.
10. **Output:** The answer and supporting evidence are displayed in the recording workspace.

---

## Deployment

### Frontend – Vercel

The React frontend is deployed using Vercel.

Deployment steps:

1. Connect the GitHub repository to Vercel.
2. Select the frontend directory as the root directory.
3. Configure the build command:

```bash
npm run build
```

4. Configure the output directory:

```text
dist
```

5. Add the correct backend API URL as a frontend environment variable.
6. Deploy the application.

### Backend – Render

The FastAPI backend is deployed using Render.

Typical configuration:

- Runtime: Python
- Root directory: `backend`
- Build command: `pip install -r requirements.txt`
- Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`

Configure the required backend environment variables and CORS origins in Render.

For long-running video processing, use an appropriate background worker and persistent storage architecture.

---

## ⚠️ Important Notes & Limitations

- YouTube may restrict automated video downloads from cloud-hosted servers.
- Availability of transcripts depends on the source video and supported retrieval methods.
- Direct video uploads provide an alternative when URL-based importing is unavailable.
- Long video processing requires sufficient server memory, CPU, storage, and processing time.
- Render's temporary filesystem should not be treated as permanent storage.
- External API usage may require valid API credentials and may incur charges.

---

## Future Enhancements

- More reliable video URL importing.
- Improved background processing and job tracking.
- Faster large-video uploads.
- Real-time transcription progress.
- Multilingual transcription.
- Automatic video summarization.
- Export transcripts in PDF and TXT formats.
- Advanced semantic search.
- More detailed AI-generated insights.
- Improved scalability and persistent cloud storage.

---

## Project Objective

The objective of EchoTrace is to make video content easier to understand, search, and interact with through AI.

By combining video processing, speech recognition, semantic retrieval, and Large Language Models, EchoTrace reduces the effort required to find meaningful information in lengthy recordings.

---

## Author

**Manmeet kaur**

- GitHub: https://github.com/manmeetkaur18

---
