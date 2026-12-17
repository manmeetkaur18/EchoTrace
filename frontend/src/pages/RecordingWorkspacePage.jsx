import React, { useRef, useState, useEffect, useCallback } from 'react';
import { useParams, useNavigate, useSearchParams } from 'react-router-dom';
import {
  ArrowLeft,
  Clock,
  Calendar,
  Layers,
  Trash2,
  AlertTriangle,
  Loader2,
  RefreshCw,
  Columns2,
  Maximize2,
  FileText,
  Upload,
  GraduationCap,
} from 'lucide-react';
import MediaPlayer from '../components/MediaPlayer';
import TranscriptViewer from '../components/TranscriptViewer';
import AIChatPanel from '../components/AIChatPanel';
import { StatusBadge, STAGE_LABELS } from '../components/RecordingCard';
import { getRecordingStatus, getRecordingTranscript } from '../api';

const LAYOUT_STORAGE_KEY = 'echotrace_workspace_layout';
const SPLIT_STORAGE_KEY = 'echotrace_workspace_split_pct';

const LAYOUT_OPTIONS = [
  { id: 'side-by-side', label: 'Side by Side', icon: Columns2, defaultPct: 45 },
  { id: 'focus-video', label: 'Focus Mode', icon: Maximize2, defaultPct: 60 },
  { id: 'transcript-focus', label: 'Transcript Focus', icon: FileText, defaultPct: 34 },
];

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

function readStoredLayout() {
  try {
    const saved = localStorage.getItem(LAYOUT_STORAGE_KEY);
    if (LAYOUT_OPTIONS.some((opt) => opt.id === saved)) return saved;
  } catch (_) {}
  return 'side-by-side';
}

function readStoredSplitPct() {
  try {
    const raw = parseFloat(localStorage.getItem(SPLIT_STORAGE_KEY));
    if (!isNaN(raw) && raw >= 32 && raw <= 68) return raw;
  } catch (_) {}
  return 45;
}

export default function RecordingWorkspacePage({
  recordings,
  onDeleteRecording,
  onRetryRecording,
  onOpenTranscriptImport,
  onOpenFileUpload,
  onUpdateRecording,
}) {
  const { id } = useParams();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const playerRef = useRef(null);
  const splitContainerRef = useRef(null);

  const [currentRecording, setCurrentRecording] = useState(() => {
    return recordings.find((r) => r.recording_id === id) || null;
  });
  const [transcriptChunks, setTranscriptChunks] = useState([]);
  const [isLoadingTranscript, setIsLoadingTranscript] = useState(false);
  const [transcriptError, setTranscriptError] = useState('');
  const [currentTime, setCurrentTime] = useState(0);
  const [targetSeekTime, setTargetSeekTime] = useState(() => {
    const t = parseFloat(searchParams.get('t'));
    return !isNaN(t) && t >= 0 ? t : null;
  });
  const [loadError, setLoadError] = useState(null);
  const loadedTranscriptIdRef = useRef(null);
  const transcriptRequestIdRef = useRef(0);

  const [layoutMode, setLayoutMode] = useState(readStoredLayout);
  const [customLeftPct, setCustomLeftPct] = useState(readStoredSplitPct);
  const [isDraggingSplit, setIsDraggingSplit] = useState(false);
  const [mobileSection, setMobileSection] = useState('both'); // 'transcript' | 'ai' | 'both'

  // Sync state if id or recordings prop changes
  useEffect(() => {
    const found = recordings.find((r) => r.recording_id === id);
    if (found) {
      setCurrentRecording(found);
    }
  }, [id, recordings]);

  const loadTranscript = useCallback(async (targetId, force = false) => {
    if (!targetId) return;
    if (!force && loadedTranscriptIdRef.current === targetId) return;

    const reqSeq = ++transcriptRequestIdRef.current;
    setIsLoadingTranscript(true);
    setTranscriptError('');

    try {
      const trData = await getRecordingTranscript(targetId);
      if (transcriptRequestIdRef.current !== reqSeq) return;
      loadedTranscriptIdRef.current = targetId;
      setTranscriptChunks(trData.chunks || []);
    } catch (err) {
      if (transcriptRequestIdRef.current !== reqSeq) return;
      loadedTranscriptIdRef.current = null;
      setTranscriptError(err?.message || 'Failed to load transcript.');
    } finally {
      if (transcriptRequestIdRef.current === reqSeq) {
        setIsLoadingTranscript(false);
      }
    }
  }, []);

  // Load recording metadata when route id changes
  useEffect(() => {
    if (!id) return;
    let isMounted = true;
    loadedTranscriptIdRef.current = null;
    transcriptRequestIdRef.current += 1;
    setTranscriptChunks([]);
    setTranscriptError('');

    const loadData = async () => {
      try {
        setLoadError(null);
        const meta = await getRecordingStatus(id);
        if (!isMounted) return;
        setCurrentRecording(meta);
        onUpdateRecording?.(meta);
      } catch (err) {
        if (isMounted) {
          setLoadError(err.message || 'Failed to load recording');
        }
      }
    };

    loadData();

    return () => {
      isMounted = false;
    };
  }, [id]);

  // Ensure transcript always loads whenever recording enters 'ready' (including fast in-place transcript imports)
  const activeRecId = currentRecording?.recording_id;
  const activeRecStatus = currentRecording?.status;
  useEffect(() => {
    if (!id || activeRecId !== id) return;
    if (activeRecStatus === 'ready') {
      loadTranscript(id, transcriptChunks.length === 0);
    } else if (activeRecStatus && activeRecStatus !== 'ready') {
      loadedTranscriptIdRef.current = null;
      setTranscriptChunks([]);
      setTranscriptError('');
    }
  }, [id, activeRecId, activeRecStatus, currentRecording?.chunk_count, loadTranscript]);

  // Polling if recording is actively processing (depends only on id & status so progress ticks don't reset the timer)
  useEffect(() => {
    if (!activeRecId || activeRecStatus !== 'processing') return;
    let cancelled = false;

    const interval = setInterval(async () => {
      try {
        const meta = await getRecordingStatus(activeRecId);
        if (cancelled) return;
        setCurrentRecording(meta);
        onUpdateRecording?.(meta);

        if (
          meta.status === 'ready' ||
          meta.status === 'failed' ||
          meta.status === 'waiting_for_transcript'
        ) {
          clearInterval(interval);
        }
      } catch (err) {
        console.error('Polling error:', err);
      }
    }, 2500);

    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [activeRecId, activeRecStatus]);

  const handleSelectLayout = useCallback((mode) => {
    setLayoutMode(mode);
    try {
      localStorage.setItem(LAYOUT_STORAGE_KEY, mode);
    } catch (_) {}
  }, []);

  // Drag-resize handler for desktop split columns
  useEffect(() => {
    if (!isDraggingSplit) return;

    const handlePointerMove = (e) => {
      const container = splitContainerRef.current;
      if (!container) return;
      const rect = container.getBoundingClientRect();
      if (rect.width <= 0) return;

      const rawPct = ((e.clientX - rect.left) / rect.width) * 100;
      const clamped = Math.round(Math.max(32, Math.min(68, rawPct)) * 10) / 10;
      setCustomLeftPct(clamped);
      setLayoutMode('side-by-side');
      try {
        localStorage.setItem(SPLIT_STORAGE_KEY, String(clamped));
        localStorage.setItem(LAYOUT_STORAGE_KEY, 'side-by-side');
      } catch (_) {}
    };

    const handlePointerUp = () => {
      setIsDraggingSplit(false);
    };

    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', handlePointerUp);
    return () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', handlePointerUp);
    };
  }, [isDraggingSplit]);

  const handleResizerDoubleClick = () => {
    setCustomLeftPct(45);
    setLayoutMode('side-by-side');
    try {
      localStorage.setItem(SPLIT_STORAGE_KEY, '45');
      localStorage.setItem(LAYOUT_STORAGE_KEY, 'side-by-side');
    } catch (_) {}
  };

  const handleSeek = useCallback((seconds) => {
    setTargetSeekTime(seconds);
    if (playerRef.current) {
      playerRef.current.seekTo(seconds);
    }
  }, []);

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

  const activeLayoutOption = LAYOUT_OPTIONS.find((opt) => opt.id === layoutMode) || LAYOUT_OPTIONS[0];
  const leftWidthPct = layoutMode === 'side-by-side' ? customLeftPct : activeLayoutOption.defaultPct;

  return (
    <div className={`workspace-page workspace-mode-${layoutMode}`}>
      {/* Workspace Header / Breadcrumbs + Layout Selector */}
      <div className="workspace-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', minWidth: 0, flex: '1 1 240px' }}>
          <button
            className="btn btn-ghost btn-icon btn-sm"
            onClick={() => navigate('/recordings')}
            title="Back to recordings"
            aria-label="Back to recordings"
          >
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

        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
          <div className="workspace-layout-controls" role="group" aria-label="Workspace layout mode">
            {LAYOUT_OPTIONS.map((opt) => {
              const Icon = opt.icon;
              const isActive = layoutMode === opt.id;
              return (
                <button
                  key={opt.id}
                  type="button"
                  className={`workspace-layout-btn${isActive ? ' active' : ''}`}
                  onClick={() => handleSelectLayout(opt.id)}
                  title={opt.label}
                  aria-pressed={isActive}
                >
                  <Icon size={13} />
                  <span className="layout-label-text">{opt.label}</span>
                </button>
              );
            })}
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <Clock size={12} /> {formatDuration(currentRecording.duration_seconds)}
            </span>
            {currentRecording.chunk_count != null && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <Layers size={12} /> {currentRecording.chunk_count} sections
              </span>
            )}
            <span style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
              <Calendar size={12} /> {formatDate(currentRecording.created_at)}
            </span>
          </div>

          {currentRecording.status === 'ready' && (
            <button
              className="btn btn-ghost btn-sm"
              onClick={() => navigate(`/study?recording=${currentRecording.recording_id}`)}
              title="Open this recording in Study Mode"
            >
              <GraduationCap size={14} /> Study Mode
            </button>
          )}
          <button
            className="btn btn-ghost btn-icon btn-sm"
            style={{ color: 'var(--color-danger)' }}
            onClick={() => onDeleteRecording(currentRecording.recording_id)}
            title="Delete this recording"
            aria-label="Delete this recording"
          >
            <Trash2 size={15} />
          </button>
        </div>
      </div>

      {/* Processing Alert Banner */}
      {currentRecording.status === 'processing' && (
        <div className="alert alert-warning animate-fade-up" style={{ flexShrink: 0, flexDirection: 'column', gap: 'var(--space-2)' }}>
          <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--space-3)' }}>
            <Loader2 size={16} style={{ animation: 'spin 1s linear infinite', flexShrink: 0, marginTop: 2 }} />
            <div className="alert-body" style={{ flex: 1 }}>
              <p className="alert-title" style={{ display: 'flex', justifyContent: 'space-between', gap: 'var(--space-2)' }}>
                <span>{STAGE_LABELS[currentRecording.processing_stage] || 'Processing'}</span>
                {typeof currentRecording.progress_percent === 'number' && (
                  <span>{currentRecording.progress_percent}%</span>
                )}
              </p>
              <p className="alert-message">
                {currentRecording.stage_detail || 'Running asynchronously in the background worker. You can refresh safely anytime—playback and Q&A will unlock automatically once complete.'}
              </p>
            </div>
          </div>
          {typeof currentRecording.progress_percent === 'number' && (
            <div style={{ width: '100%', height: 5, borderRadius: 999, background: 'var(--color-border-subtle)', overflow: 'hidden' }}>
              <div
                style={{
                  width: `${Math.max(4, Math.min(100, currentRecording.progress_percent))}%`,
                  height: '100%',
                  background: 'var(--color-accent)',
                  transition: 'width 250ms ease',
                }}
              />
            </div>
          )}
        </div>
      )}

      {/* Waiting for Transcript / Transcript Required Banner */}
      {currentRecording.status === 'waiting_for_transcript' && (
        <div className="alert alert-warning animate-fade-up" style={{ flexShrink: 0, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <FileText size={18} style={{ flexShrink: 0 }} />
            <div className="alert-body">
              <p className="alert-title">Transcript Required — Embedded Playback Available</p>
              <p className="alert-message">
                {currentRecording.error_message ||
                  'Embedded playback is preserved. Import an .srt/.vtt transcript, paste text, or upload the video directly to unlock Ask AI, Search & Q&A, and Study Mode.'}
              </p>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
            {onOpenTranscriptImport && (
              <button
                className="btn btn-primary btn-sm"
                onClick={() =>
                  onOpenTranscriptImport({
                    recordingId: currentRecording.recording_id,
                    sourceUrl: currentRecording.source_url || '',
                    thumbnailUrl: currentRecording.thumbnail_url || '',
                    title: /^https?:\/\//i.test(currentRecording.original_filename || '')
                      ? ''
                      : currentRecording.original_filename || '',
                  })
                }
              >
                <FileText size={12} /> Import Transcript Instead
              </button>
            )}
            <button
              className="btn btn-secondary btn-sm"
              onClick={() => navigate(`/study?recording=${currentRecording.recording_id}`)}
            >
              <GraduationCap size={12} /> Open in Study Mode
            </button>
            {onOpenFileUpload && (
              <button
                className="btn btn-secondary btn-sm"
                onClick={onOpenFileUpload}
              >
                <Upload size={12} /> Upload Video File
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

      {/* Failure Banner */}
      {currentRecording.status === 'failed' && (
        <div className="alert alert-danger animate-fade-up" style={{ flexShrink: 0, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <AlertTriangle size={18} style={{ flexShrink: 0 }} />
            <div className="alert-body">
              <p className="alert-title">
                {currentRecording.source_url ? 'Download Blocked — Transcript Required' : 'Processing Failed'}
              </p>
              <p className="alert-message">{currentRecording.error_message || 'We could not finish preparing this recording.'}</p>
            </div>
          </div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
            {currentRecording.retryable !== false &&
              (currentRecording.source_url || /^https?:\/\//i.test(currentRecording.original_filename || '')) &&
              onRetryRecording && (
              <button
                className="btn btn-secondary btn-sm"
                onClick={() => onRetryRecording(currentRecording.recording_id)}
              >
                <RefreshCw size={12} /> Retry Import
              </button>
            )}
            {(currentRecording.source_url || currentRecording.platform === 'youtube' || currentRecording.platform === 'ted' || currentRecording.platform === 'vimeo') && onOpenTranscriptImport && (
              <button
                className="btn btn-primary btn-sm"
                onClick={() =>
                  onOpenTranscriptImport({
                    recordingId: currentRecording.recording_id,
                    sourceUrl: currentRecording.source_url || '',
                    thumbnailUrl: currentRecording.thumbnail_url || '',
                    title: /^https?:\/\//i.test(currentRecording.original_filename || '')
                      ? ''
                      : currentRecording.original_filename || '',
                  })
                }
              >
                <FileText size={12} /> Import Transcript Instead
              </button>
            )}
            <button
              className="btn btn-secondary btn-sm"
              onClick={() => navigate(`/study?recording=${currentRecording.recording_id}`)}
            >
              <GraduationCap size={12} /> Open in Study Mode
            </button>
            {(currentRecording.source_url || currentRecording.platform === 'youtube' || currentRecording.platform === 'ted' || currentRecording.platform === 'vimeo') && onOpenFileUpload && (
              <button
                className="btn btn-secondary btn-sm"
                onClick={onOpenFileUpload}
              >
                <Upload size={12} /> Upload Video File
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

      {/* Side-by-Side Split Workspace */}
      <div ref={splitContainerRef} className="workspace-split">
        {/* Left Panel: Single Persistent Media Player + AI Q&A */}
        <div className="workspace-left-col" style={{ width: `${leftWidthPct}%` }}>
          <div className="workspace-player-slot">
            <MediaPlayer
              ref={playerRef}
              recording={currentRecording}
              onTimeUpdate={setCurrentTime}
              targetSeekTime={targetSeekTime}
            />
          </div>

          {/* Mobile Section Navigation (hidden on desktop/tablet) */}
          <div className="workspace-mobile-tabs" role="tablist" aria-label="Workspace sections">
            <button
              type="button"
              role="tab"
              aria-selected={mobileSection === 'both'}
              className={`workspace-mobile-tab${mobileSection === 'both' ? ' active' : ''}`}
              onClick={() => setMobileSection('both')}
            >
              All
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mobileSection === 'transcript'}
              className={`workspace-mobile-tab${mobileSection === 'transcript' ? ' active' : ''}`}
              onClick={() => setMobileSection('transcript')}
            >
              Transcript
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={mobileSection === 'ai'}
              className={`workspace-mobile-tab${mobileSection === 'ai' ? ' active' : ''}`}
              onClick={() => setMobileSection('ai')}
            >
              Ask AI
            </button>
          </div>

          <div className={`workspace-ai-slot${mobileSection === 'transcript' ? ' mobile-hidden' : ''}`}>
            <AIChatPanel
              activeRecordingId={currentRecording.status === 'ready' ? currentRecording.recording_id : null}
              onSeek={handleSeek}
            />
          </div>
        </div>

        {/* Resizable Split Handle (Desktop) */}
        <div
          className={`workspace-resizer${isDraggingSplit ? ' dragging' : ''}`}
          role="separator"
          aria-orientation="vertical"
          aria-label="Resize video and transcript panels"
          aria-valuenow={Math.round(leftWidthPct)}
          aria-valuemin={32}
          aria-valuemax={68}
          tabIndex={0}
          title="Drag to resize panels (double-click to reset to 45%)"
          onPointerDown={(e) => {
            e.preventDefault();
            setIsDraggingSplit(true);
          }}
          onDoubleClick={handleResizerDoubleClick}
          onKeyDown={(e) => {
            if (e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
              e.preventDefault();
              const delta = e.key === 'ArrowRight' ? 3 : -3;
              const next = Math.max(32, Math.min(68, leftWidthPct + delta));
              setCustomLeftPct(next);
              setLayoutMode('side-by-side');
              try {
                localStorage.setItem(SPLIT_STORAGE_KEY, String(next));
                localStorage.setItem(LAYOUT_STORAGE_KEY, 'side-by-side');
              } catch (_) {}
            }
          }}
        />

        {/* Right Panel: Independently Scrollable Transcript */}
        <div className={`workspace-right-col${mobileSection === 'ai' ? ' mobile-hidden' : ''}`}>
          <TranscriptViewer
            chunks={transcriptChunks}
            currentTime={currentTime}
            onSeek={handleSeek}
            isLoading={isLoadingTranscript}
            error={transcriptError}
            onRetry={() => loadTranscript(id, true)}
          />
        </div>
      </div>
    </div>
  );
}
