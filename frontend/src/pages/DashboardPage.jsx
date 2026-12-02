import React from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Upload,
  FolderOpen,
  Search,
  Sparkles,
  Clock,
  CheckCircle2,
  Loader2,
  FileAudio,
  ArrowRight
} from 'lucide-react';
import RecordingCard from '../components/RecordingCard';
import EmptyState from '../components/EmptyState';

export default function DashboardPage({ recordings, onOpenUpload, onSelectRecording, onDeleteRecording, onRetryRecording }) {
  const navigate = useNavigate();

  // Compute real stats from actual backend recordings
  const totalCount = recordings.length;
  const readyCount = recordings.filter(r => r.status === 'ready').length;
  const processingCount = recordings.filter(r => r.status === 'processing').length;
  const failedCount = recordings.filter(r => r.status === 'failed').length;

  const totalDurationSeconds = recordings.reduce((acc, r) => acc + (r.duration_seconds || 0), 0);
  const totalMinutes = Math.round(totalDurationSeconds / 60);

  // Recent 4 recordings
  const recentRecordings = recordings.slice(0, 4);

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      {/* Welcome Banner */}
      <div className="card" style={{
        background: 'linear-gradient(180deg, rgba(99, 102, 241, 0.08) 0%, rgba(24, 24, 27, 0.6) 100%)',
        border: '1px solid var(--color-border-default)',
        padding: 'var(--space-6)',
        display: 'flex',
        flexDirection: 'column',
        gap: 'var(--space-4)'
      }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 'var(--space-4)' }}>
          <div style={{ maxWidth: 640 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)' }}>
              <span className="badge badge-ready" style={{ fontSize: '11px', textTransform: 'uppercase' }}>
                <Sparkles size={11} /> Production Ready
              </span>
            </div>
            <h2 style={{ fontSize: 'var(--text-3xl)', fontWeight: 'var(--weight-bold)', color: 'var(--color-text-primary)', letterSpacing: '-0.02em', marginBottom: 'var(--space-2)' }}>
              Welcome to EchoTrace
            </h2>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
              AI-powered multimedia search and evidence retrieval platform. Upload podcasts, lectures, or meetings to transcribe with timestamps, index semantic vectors, and ask natural language questions with timestamped citations.
            </p>
          </div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
            <button className="btn btn-primary" onClick={onOpenUpload}>
              <Upload size={14} /> Upload Media
            </button>
            <button className="btn btn-secondary" onClick={() => navigate('/recordings')}>
              <FolderOpen size={14} /> View All
            </button>
          </div>
        </div>
      </div>

      {/* Metrics Row */}
      <div className="stats-grid">
        <div className="stat-card">
          <span className="stat-label">Total Recordings</span>
          <span className="stat-value">{totalCount}</span>
          <span className="stat-sub">Across all uploaded media</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Indexed & Ready</span>
          <span className="stat-value" style={{ color: 'var(--color-success)' }}>{readyCount}</span>
          <span className="stat-sub">Indexed in ChromaDB</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Processing</span>
          <span className="stat-value" style={{ color: processingCount > 0 ? 'var(--color-warning)' : 'var(--color-text-primary)' }}>
            {processingCount}
          </span>
          <span className="stat-sub">{processingCount > 0 ? 'Transcribing & embedding' : 'Idle'}</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Audio Duration</span>
          <span className="stat-value">{totalMinutes}m</span>
          <span className="stat-sub">Total media indexed</span>
        </div>
      </div>

      {/* Processing Alert Banner if any actively processing */}
      {processingCount > 0 && (
        <div className="alert alert-warning animate-fade-up">
          <Loader2 size={16} style={{ animation: 'spin 1s linear infinite', flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-title">{processingCount} recording(s) currently processing</p>
            <p className="alert-message">
              The ingestion pipeline is running audio extraction, Whisper transcription, chunking, and Gemini vector embedding in the background. Status will update automatically.
            </p>
          </div>
        </div>
      )}

      {/* Recent Recordings Section */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Recent Recordings
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Quick access to your latest processed audio and video files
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
            description="Upload your first audio or video file to start transcribing and searching."
          >
            <button className="btn btn-primary" onClick={onOpenUpload}>
              <Upload size={14} /> Upload First Recording
            </button>
          </EmptyState>
        ) : (
          <div className="recordings-grid">
            {recentRecordings.map(recording => (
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
                Search & Ask Questions
              </p>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                Ask natural-language questions grounded in your ready recordings
              </p>
            </div>
          </div>
          <button className="btn btn-secondary btn-sm" onClick={() => navigate('/search')}>
            Go to Search <ArrowRight size={12} />
          </button>
        </div>
      )}
    </div>
  );
}
