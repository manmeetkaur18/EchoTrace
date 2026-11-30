import React from 'react';
import { Mic, Film, Clock, Trash2, Play, CheckCircle, Loader2, AlertCircle, Upload } from 'lucide-react';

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
  ready:      { label: 'Ready',      className: 'badge-ready',      Icon: CheckCircle },
  processing: { label: 'Processing', className: 'badge-processing', Icon: Loader2    },
  uploaded:   { label: 'Queued',     className: 'badge-uploaded',   Icon: Upload     },
  failed:     { label: 'Failed',     className: 'badge-failed',     Icon: AlertCircle},
};

export function StatusBadge({ status }) {
  const cfg = STATUS_CONFIG[status] || { label: status, className: 'badge-default', Icon: null };
  const { Icon } = cfg;
  return (
    <span className={`badge ${cfg.className}`}>
      {Icon && <Icon size={10} strokeWidth={2.5} style={status === 'processing' ? { animation: 'spin 1s linear infinite' } : {}} />}
      {cfg.label}
    </span>
  );
}

export default function RecordingCard({ recording, isActive, onSelect, onDelete }) {
  const isVideo = recording.media_type === 'video';
  const dur = formatDuration(recording.duration_seconds);
  const date = formatDate(recording.created_at);
  const size = formatFileSize(recording.file_size);

  const handleDelete = (e) => {
    e.stopPropagation();
    onDelete(recording.recording_id);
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
          {isVideo
            ? <Film size={18} color="var(--color-text-secondary)" />
            : <Mic  size={18} color="var(--color-text-secondary)" />}
        </div>
        <div style={{ flex: 1, minWidth: 0 }}>
          <p className="recording-card-name">{recording.original_filename}</p>
        </div>
        <StatusBadge status={recording.status} />
      </div>

      {recording.status === 'failed' && recording.error_message && (
        <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-danger)', lineHeight: 'var(--leading-relaxed)', padding: '0 var(--space-1)' }}>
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
        {recording.status === 'ready' && (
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
