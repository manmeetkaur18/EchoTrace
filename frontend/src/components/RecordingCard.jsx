import React from 'react';
import { Mic, Film, FileText, Clock, Trash2, Play, CheckCircle, Loader2, AlertCircle, Upload, RefreshCw } from 'lucide-react';

function formatDuration(seconds) {
  if (!seconds || seconds <= 0) return null;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatDate(val) {
  if (!val) return '';
  const ms = typeof val === 'number' ? (val < 1e11 ? val * 1000 : val) : Date.parse(val);
  if (isNaN(ms)) return '';
  const d = new Date(ms);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

function formatFileSize(bytes) {
  if (!bytes) return '';
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const STATUS_CONFIG = {
  ready:                  { label: 'Completed',              className: 'badge-ready',      Icon: CheckCircle },
  completed:              { label: 'Completed',              className: 'badge-ready',      Icon: CheckCircle },
  processing:             { label: 'Processing',             className: 'badge-processing', Icon: Loader2     },
  waiting_for_transcript: { label: 'Waiting for transcript', className: 'badge-uploaded',   Icon: FileText    },
  uploaded:               { label: 'Queued',                 className: 'badge-uploaded',   Icon: Upload      },
  failed:                 { label: 'Failed',                 className: 'badge-failed',     Icon: AlertCircle },
};

export const STAGE_LABELS = {
  uploading: 'Uploading',
  upload_completed: 'Upload completed',
  queued: 'Queued',
  url_validated: 'URL validated',
  validating_url: 'URL validated',
  metadata_retrieved: 'Metadata retrieved',
  fetching_metadata: 'Metadata retrieved',
  fetching_video: 'Metadata retrieved',
  fetching_transcript: 'Fetching transcript',
  video_playable: 'Video playable',
  requires_user_transcript: 'Requires user-provided transcript',
  processing_transcript: 'Transcript processing',
  transcript_available: 'Transcript available',
  waiting_for_transcript: 'Requires user-provided transcript',
  downloading_media: 'Downloading media',
  downloading: 'Downloading media',
  normalizing_media: 'Extracting audio',
  extracting_audio: 'Extracting audio',
  transcribing: 'Transcribing',
  chunking_transcript: 'Transcript processing',
  generating_embeddings: 'Indexing',
  indexing: 'Indexing',
  indexing_transcript: 'Indexing',
  generating_results: 'Generating results',
  generating_transcript: 'Generating transcript',
  ready: 'Completed',
  completed: 'Completed',
  failed: 'Failed',
};

export function StatusBadge({ status, processingStage }) {
  const cfg = STATUS_CONFIG[status] || { label: status, className: 'badge-default', Icon: null };
  const { Icon } = cfg;
  const label = (status === 'processing' || status === 'waiting_for_transcript') && processingStage && STAGE_LABELS[processingStage]
    ? STAGE_LABELS[processingStage]
    : cfg.label;
  return (
    <span className={`badge ${cfg.className}`}>
      {Icon && <Icon size={10} strokeWidth={2.5} style={status === 'processing' ? { animation: 'spin 1s linear infinite' } : {}} />}
      {label}
    </span>
  );
}

export default function RecordingCard({ recording, isActive, onSelect, onDelete, onRetry }) {
  const isVideo = recording.media_type === 'video';
  const isTranscript = recording.media_type === 'transcript';
  const dur = formatDuration(recording.duration_seconds);
  const date = formatDate(recording.created_at);
  const size = formatFileSize(recording.file_size);
  const canRetry =
    recording.status === 'failed' &&
    recording.retryable !== false &&
    Boolean(
      recording.source_url || (recording.original_filename && /^https?:\/\//i.test(recording.original_filename))
    );

  const handleDelete = (e) => {
    e.stopPropagation();
    onDelete(recording.recording_id);
  };

  const handleRetry = (e) => {
    e.stopPropagation();
    onRetry?.(recording.recording_id);
  };

  return (
    <article
      className={`recording-card${isActive ? ' active' : ''}`}
      onClick={() => onSelect(recording)}
      tabIndex={0}
      role="button"
      aria-pressed={isActive}
      onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(recording); } }}
      aria-label={`Recording: ${recording.original_filename}`}
    >
      <div className="recording-card-header">
        <div className="recording-card-icon">
          {isTranscript
            ? <FileText size={18} color="var(--color-accent-fg)" />
            : isVideo
              ? <Film size={18} color="var(--color-text-secondary)" />
              : <Mic  size={18} color="var(--color-text-secondary)" />}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <p className="recording-card-name">{recording.original_filename}</p>
        </div>
        <StatusBadge status={recording.status} processingStage={recording.processing_stage} />
      </div>

      {recording.status === 'processing' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {recording.stage_detail && (
            <p className="truncate" style={{ fontSize: 11, color: 'var(--color-text-muted)' }}>
              {recording.stage_detail}
            </p>
          )}
          {typeof recording.progress_percent === 'number' && (
            <div
              style={{
                width: '100%',
                height: 4,
                borderRadius: 999,
                background: 'var(--color-border-subtle)',
                overflow: 'hidden',
              }}
            >
              <div
                style={{
                  width: `${Math.max(4, Math.min(100, recording.progress_percent))}%`,
                  height: '100%',
                  background: 'var(--color-accent)',
                  transition: 'width 250ms ease',
                }}
              />
            </div>
          )}
        </div>
      )}

      {(recording.status === 'failed' || recording.status === 'waiting_for_transcript') && recording.error_message && (
        <p
          style={{
            fontSize: 'var(--text-xs)',
            color: recording.status === 'waiting_for_transcript' ? 'var(--color-warning)' : 'var(--color-danger)',
            lineHeight: 'var(--leading-relaxed)',
            padding: '0 var(--space-1)',
          }}
        >
          {recording.error_message}
        </p>
      )}

      <div className="recording-card-meta">
        {dur && (
          <span style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-1)' }}>
            <Clock size={11} />
            {dur}
          </span>
        )}
        {size && <span>{size}</span>}
        {date && <span style={{ marginLeft: 'auto' }}>{date}</span>}
      </div>

      <div className="recording-card-actions">
        {(recording.status === 'ready' || recording.status === 'waiting_for_transcript') && (
          <button
            className="btn btn-secondary btn-sm"
            onClick={e => { e.stopPropagation(); onSelect(recording); }}
            aria-label="Open recording"
            style={{ gap: 'var(--space-1)' }}
          >
            <Play size={12} />
            Open
          </button>
        )}
        {canRetry && onRetry && (
          <button
            className="btn btn-secondary btn-sm"
            onClick={handleRetry}
            aria-label="Retry URL import"
            style={{ gap: 'var(--space-1)' }}
          >
            <RefreshCw size={12} />
            Retry
          </button>
        )}
        <button
          className="btn btn-ghost btn-icon btn-sm"
          style={{ marginLeft: 'auto', color: 'var(--color-text-muted)' }}
          onClick={handleDelete}
          aria-label="Delete recording"
          title="Delete recording"
        >
          <Trash2 size={14} />
        </button>
      </div>
    </article>
  );
}
