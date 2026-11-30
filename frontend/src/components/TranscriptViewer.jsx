import React, { useRef, useEffect } from 'react';
import { FileText, Loader2 } from 'lucide-react';
import EmptyState from './EmptyState';

function formatTime(seconds) {
  if (seconds == null || isNaN(seconds)) return '0:00';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
  return `${m}:${String(s).padStart(2,'0')}`;
}

export default function TranscriptViewer({ chunks, currentTime, onSeek, isLoading }) {
  const activeRef = useRef(null);

  // Find the active chunk by current playback time
  const activeIndex = chunks.findIndex((chunk, i) => {
    const start = chunk.start ?? 0;
    const end = chunk.end ?? (chunks[i + 1]?.start ?? Infinity);
    return currentTime >= start && currentTime < end;
  });

  // Auto-scroll to active chunk
  useEffect(() => {
    if (activeRef.current) {
      activeRef.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    }
  }, [activeIndex]);

  return (
    <div className="transcript-container" style={{ height: '100%' }}>
      <div className="transcript-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <FileText size={15} color="var(--color-text-muted)" />
          <span style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)' }}>Transcript</span>
        </div>
        {chunks.length > 0 && (
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            {chunks.length} segments
          </span>
        )}
      </div>

      <div className="transcript-scroll" aria-label="Transcript segments" aria-live="polite">
        {isLoading && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--space-3)', padding: 'var(--space-8)', color: 'var(--color-text-muted)' }}>
            <Loader2 size={20} style={{ animation: 'spin 1s linear infinite' }} />
            <p style={{ fontSize: 'var(--text-sm)' }}>Loading transcript…</p>
          </div>
        )}

        {!isLoading && chunks.length === 0 && (
          <EmptyState
            icon={<FileText size={20} />}
            title="No transcript yet"
            description="Transcript will appear once the recording finishes processing."
          />
        )}

        {!isLoading && chunks.map((chunk, i) => {
          const isActive = i === activeIndex;
          return (
            <div
              key={chunk.chunk_id ?? i}
              ref={isActive ? activeRef : null}
              className={`transcript-segment${isActive ? ' active' : ''}`}
              onClick={() => onSeek?.(chunk.start ?? 0)}
              role="button"
              tabIndex={0}
              onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') onSeek?.(chunk.start ?? 0); }}
              aria-label={`Seek to ${formatTime(chunk.start)}: ${chunk.text}`}
              title={`Click to seek to ${formatTime(chunk.start)}`}
            >
              <span className="transcript-ts">{formatTime(chunk.start)}</span>
              <span className="transcript-text">{chunk.text}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
