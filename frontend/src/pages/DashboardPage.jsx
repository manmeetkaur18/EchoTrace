import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Upload,
  Link2,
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
  CheckCircle2,
  MessageSquareText,
  ChevronDown,
  ChevronUp,
  HelpCircle,
} from 'lucide-react';
import RecordingCard from '../components/RecordingCard';
import EmptyState from '../components/EmptyState';

function formatTotalRuntime(totalSeconds) {
  if (!totalSeconds || totalSeconds <= 0) return '0m';
  const totalMinutes = Math.round(totalSeconds / 60);
  if (totalMinutes < 60) return `${totalMinutes}m`;
  const hours = Math.floor(totalMinutes / 60);
  const mins = totalMinutes % 60;
  return mins > 0 ? `${hours}h ${mins}m` : `${hours}h`;
}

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
  const [showHowItWorks, setShowHowItWorks] = useState(false);

  // Unauthenticated Public Welcome Experience
  if (!user) {
    const demo = publicOverview?.demo_recording;
    const features = publicOverview?.features || [];

    const valuePillars = [
      {
        title: 'Add content your way',
        description: 'Upload an audio or video file from your device or paste a supported link.',
      },
      {
        title: 'Automatic processing',
        description: 'Your recording is prepared automatically so you can read, search, and ask questions.',
      },
      {
        title: 'Verified timestamps',
        description: 'Every answer points back to exact spoken moments so you can listen and confirm.',
      },
      {
        title: 'Your private workspace',
        description: 'Your recordings, transcripts, and conversations stay strictly inside your account.',
      },
    ];

    const steps = [
      { num: 1, title: 'Add content', detail: 'Upload a recording or paste a link' },
      { num: 2, title: 'Automatic prep', detail: 'EchoTrace writes your transcript' },
      { num: 3, title: 'Open transcript', detail: 'Read and click any moment to play' },
      { num: 4, title: 'Ask questions', detail: 'Get answers with exact timestamps' },
    ];

    return (
      <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
        {/* Product Introduction Hero */}
        <section className="hero-card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 'var(--space-4)' }}>
            <div style={{ maxWidth: 650 }}>
              <span className="badge badge-ready" style={{ fontSize: '11px', marginBottom: 'var(--space-3)' }}>
                <Sparkles size={11} /> Searchable Audio &amp; Video
              </span>
              <h2
                style={{
                  fontSize: 'var(--text-3xl)',
                  fontWeight: 'var(--weight-bold)',
                  color: 'var(--color-text-primary)',
                  letterSpacing: '-0.02em',
                  marginBottom: 'var(--space-2)',
                }}
              >
                Turn recordings into searchable transcripts and clear answers
              </h2>
              <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                EchoTrace helps you review meetings, lectures, interviews, and podcasts without scrubbing through hours of playback. Add a file or link, read the synced transcript, and ask questions in plain English.
              </p>
            </div>

            <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
              <button className="btn btn-primary" onClick={onOpenSignup}>
                <UserPlus size={14} /> Create Free Account
              </button>
              <button className="btn btn-secondary" onClick={onOpenLogin}>
                <LogIn size={14} /> Sign In
              </button>
            </div>
          </div>

          {/* Interactive Onboarding Action Hub */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
              What would you like to do?
            </p>
            <div className="action-grid">
              <button
                type="button"
                className="action-tile"
                onClick={() => onOpenUpload('file')}
                title="Sign in to upload an audio or video file"
              >
                <div className="action-tile-icon">
                  <Upload size={18} />
                </div>
                <div>
                  <p style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                    Upload a file
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                    Add an MP4 video or MP3, WAV, or M4A audio file from your computer.
                  </p>
                </div>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent-fg)', marginTop: 'auto' }}>
                  Get started <ArrowRight size={12} />
                </span>
              </button>

              <button
                type="button"
                className="action-tile"
                onClick={() => onOpenUpload('url')}
                title="Sign in to import audio or video from a web link"
              >
                <div className="action-tile-icon">
                  <Link2 size={18} />
                </div>
                <div>
                  <p style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                    Add a link
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                    Paste a supported video page, podcast feed, or direct media link.
                  </p>
                </div>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent-fg)', marginTop: 'auto' }}>
                  Import a link <ArrowRight size={12} />
                </span>
              </button>

              <button
                type="button"
                className="action-tile"
                onClick={() => navigate('/features')}
                title="See how transcription, playback, and Q&A work together"
              >
                <div className="action-tile-icon">
                  <HelpCircle size={18} />
                </div>
                <div>
                  <p style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                    See how EchoTrace works
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                    Explore features and learn how to search transcripts in seconds.
                  </p>
                </div>
                <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent-fg)', marginTop: 'auto' }}>
                  Explore guide <ArrowRight size={12} />
                </span>
              </button>
            </div>
          </div>
        </section>

        {/* Simple 4-Step Workflow */}
        <section className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Simple workflow from start to answer
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
              Everything runs automatically in four clear steps—no setup needed.
            </p>
          </div>
          <div className="onboarding-steps">
            {steps.map((step) => (
              <div key={step.num} className="onboarding-step">
                <span className="onboarding-step-num">{step.num}</span>
                <div>
                  <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                    {step.title}
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginTop: 2 }}>
                    {step.detail}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* User Value Highlights */}
        <section style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 'var(--space-4)' }}>
          {(features.length > 0 ? features : valuePillars).map((item, idx) => (
            <div key={item.id || idx} className="card" style={{ padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              <h3 style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                {item.title}
              </h3>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                {item.description}
              </p>
            </div>
          ))}
        </section>

        {/* Sample Preview */}
        {demo && (
          <section className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
                <span className="badge badge-processing" style={{ fontSize: '10px', textTransform: 'uppercase' }}>
                  Example Preview
                </span>
                <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  {demo.title}
                </h3>
              </div>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                <Film size={13} /> Sample Recording · <Clock size={12} /> {demo.duration_label}
              </span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 'var(--space-4)' }}>
              <div style={{ background: 'var(--color-bg-elevated)', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-lg)', padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase' }}>
                  Clickable Transcript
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
                    Question &amp; Answer Example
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

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-3)', paddingTop: 'var(--space-3)', borderTop: '1px solid var(--color-border-subtle)' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                <Shield size={13} /> Your uploaded recordings stay completely private to your account.
              </span>
              <button className="btn btn-primary btn-sm" onClick={() => onOpenUpload('file')}>
                <Upload size={13} /> Upload your first file
              </button>
            </div>
          </section>
        )}
      </div>
    );
  }

  // Authenticated User Dashboard
  const totalCount = recordings.length;
  const readyRecordings = recordings.filter((r) => r.status === 'ready');
  const readyCount = readyRecordings.length;
  const processingCount = recordings.filter((r) => r.status === 'processing' || r.status === 'uploaded').length;
  const totalDurationSeconds = recordings.reduce((acc, r) => acc + (r.duration_seconds || 0), 0);
  const recentRecordings = recordings.slice(0, 4);

  // Determine subtle onboarding progress step
  const stepStates = [
    {
      num: 1,
      title: 'Add content',
      detail: 'Upload a file or paste a supported link.',
      status: totalCount > 0 ? 'completed' : 'active',
    },
    {
      num: 2,
      title: 'Wait for processing',
      detail: 'EchoTrace prepares a searchable transcript for you.',
      status: totalCount === 0 ? 'upcoming' : readyCount > 0 && processingCount === 0 ? 'completed' : 'active',
    },
    {
      num: 3,
      title: 'Open your transcript',
      detail: 'Click any recording to read and jump to moments.',
      status: readyCount > 0 ? 'active' : 'upcoming',
    },
    {
      num: 4,
      title: 'Ask questions',
      detail: 'Find key takeaways with timestamped quotes.',
      status: readyCount > 0 ? 'active' : 'upcoming',
    },
  ];

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      {/* Primary Action Hub */}
      <section className="hero-card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: 'var(--space-4)' }}>
          <div style={{ maxWidth: 660 }}>
            <span className="badge badge-ready" style={{ fontSize: '11px', marginBottom: 'var(--space-2)' }}>
              <Shield size={11} /> Your Private Workspace
            </span>
            <h2 style={{ fontSize: 'var(--text-3xl)', fontWeight: 'var(--weight-bold)', color: 'var(--color-text-primary)', letterSpacing: '-0.02em', marginBottom: 'var(--space-2)' }}>
              Welcome back, {user.name}
            </h2>
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
              {totalCount === 0
                ? 'Start by uploading an audio or video file, or pasting a supported link. EchoTrace will create your transcript so you can search and ask questions.'
                : readyCount > 0
                  ? 'Add a new recording, open any ready transcript below, or ask questions across your recordings.'
                  : 'Your recording is getting ready. You can add more content anytime while processing finishes.'}
            </p>
          </div>
          {totalCount > 0 && (
            <button
              className="btn btn-secondary"
              onClick={() => navigate('/recordings')}
              title="Browse all recordings in your library"
            >
              <FolderOpen size={14} /> View All Recordings ({totalCount})
            </button>
          )}
        </div>

        {/* "What would you like to do?" Primary Actions */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.06em' }}>
            What would you like to do?
          </p>
          <div className="action-grid">
            <button
              type="button"
              className="action-tile"
              onClick={() => onOpenUpload('file')}
              title="Upload MP4 video or MP3, WAV, or M4A audio"
            >
              <div className="action-tile-icon">
                <Upload size={18} />
              </div>
              <div>
                <p style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                  Upload a file
                </p>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                  Choose an audio or video file from your device (up to 100 MB).
                </p>
              </div>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent-fg)', marginTop: 'auto' }}>
                Choose file <ArrowRight size={12} />
              </span>
            </button>

            <button
              type="button"
              className="action-tile"
              onClick={() => onOpenUpload('url')}
              title="Import from a public video link, direct media link, or podcast feed"
            >
              <div className="action-tile-icon">
                <Link2 size={18} />
              </div>
              <div>
                <p style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                  Add a link
                </p>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                  Paste a supported YouTube, video, direct audio, or podcast link.
                </p>
              </div>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent-fg)', marginTop: 'auto' }}>
                Paste link <ArrowRight size={12} />
              </span>
            </button>

            <button
              type="button"
              className="action-tile"
              onClick={() => {
                if (readyCount > 0) {
                  navigate('/search');
                } else {
                  navigate('/recordings');
                }
              }}
              title={
                readyCount > 0
                  ? 'Ask questions about your ready recordings'
                  : 'Add and finish processing a recording first to unlock Search & Q&A'
              }
            >
              <div className="action-tile-icon">
                <MessageSquareText size={18} />
              </div>
              <div>
                <p style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                  Ask a question
                </p>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                  {readyCount > 0
                    ? `Search ${readyCount} ready recording${readyCount > 1 ? 's' : ''} and jump to exact quotes.`
                    : 'Once a recording is ready, ask questions and verify timestamps here.'}
                </p>
              </div>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-accent-fg)', marginTop: 'auto' }}>
                {readyCount > 0 ? 'Open Search & Q&A' : 'View recordings'} <ArrowRight size={12} />
              </span>
            </button>
          </div>
        </div>
      </section>

      {/* Processing Progress Banner (Plain English) */}
      {processingCount > 0 && (
        <div className="alert alert-warning animate-fade-up" role="status" aria-live="polite">
          <Loader2 size={16} style={{ animation: 'spin 1s linear infinite', flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-title">
              Preparing {processingCount} recording{processingCount > 1 ? 's' : ''} for you
            </p>
            <p className="alert-message">
              EchoTrace is creating your transcript and getting everything ready to search. This updates automatically—no need to refresh.
            </p>
          </div>
        </div>
      )}

      {/* Subtle Guided Progress Steps */}
      <section className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              How to get answers from your content
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              {totalCount === 0
                ? 'Start at Step 1 by uploading a file or adding a link above.'
                : readyCount === 0
                  ? 'Step 2 is underway—your recording is being prepared automatically.'
                  : 'You are ready to open a transcript or ask questions.'}
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setShowHowItWorks((v) => !v)}
            aria-expanded={showHowItWorks}
            title="Show or hide tips for getting started"
          >
            <HelpCircle size={13} />
            {showHowItWorks ? 'Hide tips' : 'Quick tips'}
            {showHowItWorks ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
          </button>
        </div>

        <div className="onboarding-steps">
          {stepStates.map((step) => (
            <div
              key={step.num}
              className={`onboarding-step${step.status === 'active' ? ' active' : ''}${step.status === 'completed' ? ' completed' : ''}`}
            >
              <span className="onboarding-step-num" aria-hidden="true">
                {step.status === 'completed' ? <CheckCircle2 size={13} /> : step.num}
              </span>
              <div>
                <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  {step.title}
                </p>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginTop: 2 }}>
                  {step.detail}
                </p>
              </div>
            </div>
          ))}
        </div>

        {showHowItWorks && (
          <div
            className="animate-fade-up"
            style={{
              background: 'var(--color-bg-elevated)',
              border: '1px solid var(--color-border-subtle)',
              borderRadius: 'var(--radius-lg)',
              padding: 'var(--space-4)',
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
              gap: 'var(--space-4)',
              fontSize: 'var(--text-xs)',
              color: 'var(--color-text-secondary)',
              lineHeight: 'var(--leading-relaxed)',
            }}
          >
            <div>
              <p style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                What happens after I upload?
              </p>
              <p>
                EchoTrace turns spoken audio into a timestamped transcript automatically so you do not have to listen through the entire recording.
              </p>
            </div>
            <div>
              <p style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                Where are my previous recordings?
              </p>
              <p>
                Your recent recordings appear right below on the Dashboard, and every recording stays saved under My Recordings in the left sidebar.
              </p>
            </div>
            <div>
              <p style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', marginBottom: 4 }}>
                How do I ask questions?
              </p>
              <p>
                Open any ready recording or visit Search &amp; Q&amp;A, type a question, and click any timestamp in the reply to play that exact moment.
              </p>
            </div>
          </div>
        )}
      </section>

      {/* Value-Focused Workspace Overview Cards */}
      <div className="stats-grid">
        <div className="stat-card">
          <span className="stat-label">Your Recordings</span>
          <span className="stat-value">{totalCount}</span>
          <span className="stat-sub">Saved privately in your workspace</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Ready to Search</span>
          <span className="stat-value" style={{ color: 'var(--color-success)' }}>{readyCount}</span>
          <span className="stat-sub">Transcripts &amp; Q&amp;A unlocked</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">In Progress</span>
          <span className="stat-value" style={{ color: processingCount > 0 ? 'var(--color-warning)' : 'var(--color-text-primary)' }}>
            {processingCount}
          </span>
          <span className="stat-sub">{processingCount > 0 ? 'Preparing automatically' : 'Everything is up to date'}</span>
        </div>
        <div className="stat-card">
          <span className="stat-label">Total Content</span>
          <span className="stat-value">{formatTotalRuntime(totalDurationSeconds)}</span>
          <span className="stat-sub">Combined playback length</span>
        </div>
      </div>

      {/* Recent Recordings / Empty State */}
      <section style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Recent Recordings
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              {totalCount === 0
                ? 'Your uploaded files and imported links will show up here'
                : 'Open a recording to listen, read the transcript, and ask questions'}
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
            title="Your workspace is empty"
            description="Add your first audio or video to get started."
          >
            <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', justifyContent: 'center' }}>
              <button className="btn btn-primary" onClick={() => onOpenUpload('file')}>
                <Upload size={14} /> Upload your first file
              </button>
              <button className="btn btn-secondary" onClick={() => onOpenUpload('url')}>
                <Link2 size={14} /> Add a link
              </button>
            </div>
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
      </section>

      {/* Guided Next Step Callout once content is ready */}
      {readyCount > 0 && (
        <div className="card card-sm" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-3)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div style={{ width: 38, height: 38, borderRadius: 'var(--radius-md)', background: 'var(--color-accent-subtle)', display: 'flex', alignItems: 'center', justifyContent: 'center', color: 'var(--color-accent-fg)' }}>
              <Search size={18} />
            </div>
            <div>
              <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                Ready to ask a question?
              </p>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                Pick a ready recording and get direct answers linked to the exact timestamp.
              </p>
            </div>
          </div>
          <button
            className="btn btn-primary btn-sm"
            onClick={() => {
              if (readyRecordings.length === 1) {
                navigate(`/recordings/${readyRecordings[0].recording_id}`);
              } else {
                navigate('/search');
              }
            }}
          >
            {readyRecordings.length === 1 ? 'Open Transcript & Q&A' : 'Open Search & Q&A'} <ArrowRight size={12} />
          </button>
        </div>
      )}
    </div>
  );
}
