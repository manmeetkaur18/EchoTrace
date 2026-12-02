import React, { useRef, useState, useEffect } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  Clock,
  Calendar,
  Layers,
  Trash2,
  AlertTriangle,
  Loader2,
  FileAudio,
  Film,
  RefreshCw
} from 'lucide-react';
import MediaPlayer from '../components/MediaPlayer';
import TranscriptViewer from '../components/TranscriptViewer';
import AIChatPanel from '../components/AIChatPanel';
import { StatusBadge, STAGE_LABELS } from '../components/RecordingCard';
import { getRecordingStatus, getRecordingTranscript } from '../api';

function formatDuration(seconds) {
  if (!seconds || seconds <= 0) return '—';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatDate(val) {
  if (!val) return '—';
  const ms = typeof val === 'number' ? (val < 1e11 ? val * 1000 : val) : Date.parse(val);
  if (isNaN(ms)) return '—';
  const d = new Date(ms);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export default function RecordingWorkspacePage({
  recordings,
  onDeleteRecording,
  onRetryRecording,
  onUpdateRecording
}) {
  const { id } = useParams();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const playerRef = useRef(null);

  const [currentRecording, setCurrentRecording] = useState(() => {
    return recordings.find(r => r.recording_id === id) || null;
  });
  const [transcriptChunks, setTranscriptChunks] = useState([]);
  const [isLoadingTranscript, setIsLoadingTranscript] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [targetSeekTime, setTargetSeekTime] = useState(() => {
    const t = parseFloat(searchParams.get('t'));
    return !isNaN(t) && t >= 0 ? t : null;
  });
  const [loadError, setLoadError] = useState(null);

  // Sync state if id or recordings prop changes
  useEffect(() => {
    const found = recordings.find(r => r.recording_id === id);
    if (found) {
      setCurrentRecording(found);
    }
  }, [id, recordings]);

  // Load details and transcript
  useEffect(() => {
    if (!id) return;
    let isMounted = true;

    const loadData = async () => {
      try {
        setLoadError(null);
        const meta = await getRecordingStatus(id);
        if (!isMounted) return;
        setCurrentRecording(meta);
        onUpdateRecording?.(meta);

        if (meta.status === 'ready') {
          setIsLoadingTranscript(true);
          const trData = await getRecordingTranscript(id);
          if (isMounted) {
            setTranscriptChunks(trData.chunks || []);
            setIsLoadingTranscript(false);
          }
        } else {
          setTranscriptChunks([]);
        }
      } catch (err) {
        if (isMounted) {
          setLoadError(err.message || 'Failed to load recording');
          setIsLoadingTranscript(false);
        }
      }
    };

    loadData();

    return () => {
      isMounted = false;
    };
  }, [id]);

  // Polling if recording is actively processing
  useEffect(() => {
    if (!currentRecording || currentRecording.status !== 'processing') return;

    const interval = setInterval(async () => {
      try {
        const meta = await getRecordingStatus(currentRecording.recording_id);
        setCurrentRecording(meta);
        onUpdateRecording?.(meta);

        if (meta.status === 'ready') {
          clearInterval(interval);
          setIsLoadingTranscript(true);
          const trData = await getRecordingTranscript(meta.recording_id);
          setTranscriptChunks(trData.chunks || []);
          setIsLoadingTranscript(false);
        } else if (meta.status === 'failed') {
          clearInterval(interval);
        }
      } catch (err) {
        console.error('Polling error:', err);
      }
    }, 2500);

    return () => clearInterval(interval);
  }, [currentRecording]);

  const handleSeek = (seconds) => {
    setTargetSeekTime(seconds);
    if (playerRef.current) {
      playerRef.current.seekTo(seconds);
    }
  };

  if (!currentRecording && !loadError) {
    return (
      <div className="page-content" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: 300 }}>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--space-3)' }}>
          <Loader2 size={24} style={{ animation: 'spin 1s linear infinite', color: 'var(--color-accent)' }} />
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)' }}>Loading recording workspace…</p>
        </div>
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="page-content">
        <div className="alert alert-danger" style={{ maxWidth: 600, margin: 'var(--space-8) auto' }}>
          <AlertTriangle size={18} style={{ flexShrink: 0 }} />
          <div className="alert-body">
            <p className="alert-title">Recording Not Found</p>
            <p className="alert-message">{loadError}</p>
            <button className="btn btn-secondary btn-sm" style={{ marginTop: 'var(--space-3)' }} onClick={() => navigate('/recordings')}>
              <ArrowLeft size={12} /> Back to Recordings
            </button>
          </div>
        </div>
      </div>
    );
  }

  const isVideo = currentRecording.media_type === 'video';

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)', height: '100%', overflowY: 'auto' }}>
      {/* Workspace Header / Breadcrumbs */}
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-3)', paddingBottom: 'var(--space-2)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', minWidth: 0 }}>
          <button className="btn btn-ghost btn-icon btn-sm" onClick={() => navigate('/recordings')} title="Back to recordings" aria-label="Back to recordings">
            <ArrowLeft size={16} />
          </button>
          <div style={{ minWidth: 0 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Workspace /</span>
              <StatusBadge status={currentRecording.status} processingStage={currentRecording.processing_stage} />
            </div>
            <h2 className="truncate" style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              {currentRecording.original_filename}
            </h2>
          </div>
        </div>

        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <Clock size={12} /> {formatDuration(currentRecording.duration_seconds)}
            </span>
            {currentRecording.chunk_count != null && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <Layers size={12} /> {currentRecording.chunk_count} chunks
              </span>
            )}
            <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <Calendar size={12} /> {formatDate(currentRecording.created_at)}
            </span>
          </div>

          <button
            className="btn btn-ghost btn-icon btn-sm"
            style={{ color: 'var(--color-danger)' }}
            onClick={() => {
              onDeleteRecording(currentRecording.recording_id);
            }}
            title="Delete this recording"
            aria-label="Delete this recording"
          >
            <Trash2 size={15} />
          </button>
        </div>
      </div>

      {/* Processing Alert Banner */}
      {currentRecording.status === 'processing' && (
        <div className="alert alert-warning animate-fade-up">
          <Loader2 size={16} style={{ animation: 'spin 1s linear infinite', flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-title">
              {STAGE_LABELS[currentRecording.processing_stage] || 'Processing Ingestion Pipeline'}
            </p>
            <p className="alert-message">
              Retrieving media, extracting audio, transcribing with timestamps, and indexing vector chunks in ChromaDB. Playback and Q&A will activate automatically once complete.
            </p>
          </div>
        </div>
      )}

      {/* Failure Banner */}
      {currentRecording.status === 'failed' && (
        <div className="alert alert-danger animate-fade-up" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <AlertTriangle size={18} style={{ flexShrink: 0 }} />
            <div className="alert-body">
              <p className="alert-title">Ingestion Failed</p>
              <p className="alert-message">{currentRecording.error_message || 'An error occurred during ingestion.'}</p>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
            {(currentRecording.source_url || /^https?:\/\//i.test(currentRecording.original_filename || '')) && onRetryRecording && (
              <button
                className="btn btn-secondary btn-sm"
                onClick={() => onRetryRecording(currentRecording.recording_id)}
              >
                <RefreshCw size={12} /> Retry Import
              </button>
            )}
            <button
              className="btn btn-danger btn-sm"
              onClick={() => onDeleteRecording(currentRecording.recording_id)}
            >
              Delete Recording
            </button>
          </div>
        </div>
      )}

      {/* Upper Panel: Media Player */}
      <MediaPlayer
        ref={playerRef}
        recording={currentRecording}
        onTimeUpdate={setCurrentTime}
        targetSeekTime={targetSeekTime}
      />

      {/* Lower Panels: Split between AI Chat and Transcript */}
      <div style={{
        display: 'grid',
        gridTemplateColumns: 'minmax(340px, 1.2fr) minmax(300px, 1fr)',
        gap: 'var(--space-4)',
        minHeight: 460
      }}>
        {/* Left: AI Evidence Q&A */}
        <AIChatPanel
          activeRecordingId={currentRecording.status === 'ready' ? currentRecording.recording_id : null}
          onSeek={handleSeek}
        />

        {/* Right: Timestamped Transcript */}
        <TranscriptViewer
          chunks={transcriptChunks}
          currentTime={currentTime}
          onSeek={handleSeek}
          isLoading={isLoadingTranscript}
        />
      </div>
    </div>
  );
}
