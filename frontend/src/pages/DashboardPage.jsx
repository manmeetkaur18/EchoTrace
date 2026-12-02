import React from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Upload,
  FolderOpen,
  Search,
  Sparkles,
  Loader2,
  FileAudio,
  ArrowRight,
  LogIn,
  UserPlus,
  Clock,
  Shield,
  Film,
} from 'lucide-react';
import RecordingCard from '../components/RecordingCard';
import EmptyState from '../components/EmptyState';

export default function DashboardPage({
  user,
  publicOverview,
  recordings,
  onOpenUpload,
  onOpenLogin,
  onOpenSignup,
  onSelectRecording,
  onDeleteRecording,
  onRetryRecording,
}) {
  const navigate = useNavigate();

  // Unauthenticated Public Dashboard (no private recordings or user stats)
  if (!user) {
    const capabilities = publicOverview?.public_capabilities || {};
    const features = publicOverview?.features || [];
    const demo = publicOverview?.demo_recording;

    return (
      <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
        {/* Public Welcome Hero */}
        <div
          className="card"
          style={{
            background: 'linear-gradient(180deg, rgba(99, 102, 241, 0.08) 0%, rgba(24, 24, 27, 0.6) 100%)',
            border: '1px solid var(--color-border-default)',
            padding: 'var(--space-6)',
            display: 'flex',
            flexDirection: 'column',
            gap: 'var(--space-4)',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 'var(--space-4)' }}>
            <div style={{ maxWidth: 640 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)' }}>
                <span className="badge badge-ready" style={{ fontSize: '11px', textTransform: 'uppercase' }}>
                  <Sparkles size={11} /> AI Multimedia Intelligence
                </span>
              </div>
              <h2 style={{ fontSize: 'var(--text-3xl)', fontWeight: 'var(--weight-bold)', color: 'var(--color-text-primary)', letterSpacing: '-0.02em', marginBottom: 'var(--space-2)' }}>
                Welcome to EchoTrace
              </h2>
              <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                {publicOverview?.tagline ||
                  'AI-powered multimedia search and evidence retrieval platform. Upload podcasts, lectures, or meetings to transcribe with timestamps, index semantic vectors, and ask natural language questions with timestamped citations.'}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
              <button className="btn btn-primary" onClick={onOpenUpload}>
                <Upload size={14} /> Upload Video / Audio
              </button>
              <button className="btn btn-secondary" onClick={() => navigate('/features')}>
                Explore Features <ArrowRight size={13} />
              </button>
              <button className="btn btn-ghost" onClick={onOpenLogin}>
                <LogIn size={14} /> Login
              </button>
              <button className="btn btn-ghost" onClick={onOpenSignup}>
                <UserPlus size={14} /> Sign Up
              </button>
            </div>
          </div>
        </div>

        {/* Public Platform Statistics (static product capabilities, never private DB counts) */}
        <div className="stats-grid">
          <div className="stat-card">
            <span className="stat-label">Supported Formats</span>
            <span className="stat-value">{(capabilities.supported_formats || ['MP4', 'WebM', 'MP3', 'WAV', 'M4A']).length}+</span>
            <span className="stat-sub">Audio &amp; video containers</span>
          </div>
          <div className="stat-card">
            <span className="stat-label">Ingestion Sources</span>
            <span className="stat-value">{(capabilities.supported_sources || ['File', 'Video URL', 'RSS']).length}</span>
            <span className="stat-sub">Upload, URLs &amp; podcasts</span>
          </div>
          <div className="stat-card">
            <span className="stat-label">Pipeline Stages</span>
            <span className="stat-value">{capabilities.pipeline_stages || 4}</span>
            <span className="stat-sub">Extract, transcribe, chunk, embed</span>
          </div>
          <div className="stat-card">
            <span className="stat-label">Workspace Isolation</span>
            <span className="stat-value" style={{ color: 'var(--color-success)' }}>100%</span>
            <span className="stat-sub">Private per-user transcripts &amp; Q&amp;A</span>
          </div>
        </div>

        {/* Core Capabilities Overview */}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 'var(--space-4)' }}>
          {features.map((feat) => (
            <div key={feat.id} className="card" style={{ padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              <h3 style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                {feat.title}
              </h3>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                {feat.description}
              </p>
            </div>
          ))}
        </div>

        {/* Clearly Identified Demo Preview */}
        {demo && (
          <div className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
                <span className="badge badge-processing" style={{ fontSize: '10px', textTransform: 'uppercase' }}>
                  Demo Data
                </span>
                <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  {demo.title}
                </h3>
              </div>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                <Film size={13} /> Sample Preview · <Clock size={12} /> {demo.duration_label}
              </span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 'var(--space-4)' }}>
              <div style={{ background: 'var(--color-bg-elevated)', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-lg)', padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase' }}>
                  Sample Timestamped Transcript
                </p>
                {(demo.sample_transcript || []).map((seg, i) => (
                  <div key={i} style={{ display: 'flex', gap: 'var(--space-2)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                    <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--color-accent-fg)', flexShrink: 0 }}>{seg.timestamp}</span>
                    <span>{seg.text}</span>
                  </div>
                ))}
              </div>

              {demo.sample_qa && (
                <div style={{ background: 'var(--color-bg-elevated)', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-lg)', padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                  <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase' }}>
                    Sample AI Q&amp;A Output (Demo)
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                    {demo.sample_qa.question}
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                    {demo.sample_qa.answer}
                  </p>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {(demo.sample_qa.cited_timestamps || []).map((ts) => (
                      <span key={ts} className="ts-pill" style={{ cursor: 'default' }}>
                        {ts}
                      </span>
                    ))}
                  </div>
                </div>
              )}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-3)', paddingTop: 'var(--space-2)', borderTop: '1px solid var(--color-border-subtle)' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                <Shield size={13} /> Sign in or create a free account to upload media and analyze your own private recordings.
              </span>
              <button className="btn btn-primary btn-sm" onClick={onOpenUpload}>
                <Upload size={13} /> Upload &amp; Analyze Media
              </button>
            </div>
          </div>
        )}
      </div>
    );
  }

  // Authenticated User-Specific Dashboard
  const totalCount = recordings.length;
  const readyCount = recordings.filter((r) => r.status === 'ready').length;
  const processingCount = recordings.filter((r) => r.status === 'processing').length;
  const totalDurationSeconds = recordings.reduce((acc, r) => acc + (r.duration_seconds || 0), 0);
  const totalMinutes = Math.round(totalDurationSeconds / 60);
  const recentRecordings = recordings.slice(0, 4);

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      {/* Personalized Welcome Banner */}
      <div
        className="card"
        style={{
          background: 'linear-gradient(180deg, rgba(99, 102, 241, 0.08) 0%, rgba(24, 24, 27, 0.6) 100%)',
          border: '1px solid var(--color-border-default)',
          padding: 'var(--space-6)',
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-4)',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 'var(--space-4)' }}>
          <div style={{ maxWidth: 640 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)' }}>
              <span className="badge badge-ready" style={{ fontSize: '11px', textTransform: 'uppercase' }}>
                <Sparkles size={11} /> Personal Workspace
              </span>
            </div>
            <h2 style={{ fontSize: 'var(--text-3xl)', fontWeight: 'var(--weight-bold)', color: 'var(--color-text-primary)', letterSpacing: '-0.02em', marginBottom: 'var(--space-2)' }}>
              Welcome back, {user.name}
            </h2>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
              Upload audio or video files, import from supported URLs, inspect timestamped transcripts, and query your recordings with persistent Q&amp;A history.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
            <button className="btn btn-primary" onClick={onOpenUpload}>
              <Upload size={14} /> Upload Media
            </button>
            <button className="btn btn-secondary" onClick={() => navigate('/recordings')}>
              <FolderOpen size={14} /> My Recordings
            </button>
          </div>
        </div>
      </div>

      {/* User Metrics Row */}
      <div className="stats-grid">
        <div className="stat-card">
          <span className="stat-label">My Recordings</span>
          <span className="stat-value">{totalCount}</span>
          <span className="stat-sub">Private to your account</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Indexed &amp; Ready</span>
          <span className="stat-value" style={{ color: 'var(--color-success)' }}>{readyCount}</span>
          <span className="stat-sub">Searchable in ChromaDB</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Processing</span>
          <span className="stat-value" style={{ color: processingCount > 0 ? 'var(--color-warning)' : 'var(--color-text-primary)' }}>
            {processingCount}
          </span>
          <span className="stat-sub">{processingCount > 0 ? 'Transcribing & embedding' : 'Idle'}</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Media Duration</span>
          <span className="stat-value">{totalMinutes}m</span>
          <span className="stat-sub">Total indexed runtime</span>
        </div>
      </div>

      {/* Processing Alert Banner */}
      {processingCount > 0 && (
        <div className="alert alert-warning animate-fade-up">
          <Loader2 size={16} style={{ animation: 'spin 1s linear infinite', flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-title">{processingCount} recording(s) currently processing</p>
            <p className="alert-message">
              The ingestion pipeline is running audio extraction, Whisper transcription, chunking, and vector embedding in the background. Status updates automatically.
            </p>
          </div>
        </div>
      )}

      {/* Recent User Recordings */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Recent Recordings
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Quick access to your latest uploaded audio and video files
            </p>
          </div>
          {totalCount > 4 && (
            <button className="btn btn-ghost btn-sm" onClick={() => navigate('/recordings')}>
              View all ({totalCount}) <ArrowRight size={12} />
            </button>
          )}
        </div>

        {totalCount === 0 ? (
          <EmptyState
            icon={<FileAudio size={24} />}
            title="No recordings yet"
            description="Upload your first audio or video file, or import a URL to start transcribing and searching."
          >
            <button className="btn btn-primary" onClick={onOpenUpload}>
              <Upload size={14} /> Upload First Recording
            </button>
          </EmptyState>
        ) : (
          <div className="recordings-grid">
            {recentRecordings.map((recording) => (
              <RecordingCard
                key={recording.recording_id}
                recording={recording}
                isActive={false}
                onSelect={(rec) => {
                  onSelectRecording(rec);
                  navigate(`/recordings/${rec.recording_id}`);
                }}
                onDelete={onDeleteRecording}
                onRetry={onRetryRecording}
              />
            ))}
          </div>
        )}
      </div>

      {/* Quick Search Shortcut Callout */}
      {readyCount > 0 && (
        <div className="card card-sm" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-3)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div style={{ width: 36, height: 36, borderRadius: 'var(--radius-md)', background: 'var(--color-accent-subtle)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--color-accent-fg)' }}>
              <Search size={18} />
            </div>
            <div>
              <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                AI Search &amp; Evidence Q&amp;A
              </p>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                Ask natural-language questions grounded strictly in your own recordings
              </p>
            </div>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={() => navigate('/search')}>
            Open AI Search <ArrowRight size={12} />
          </button>
        </div>
      )}
    </div>
  );
}
