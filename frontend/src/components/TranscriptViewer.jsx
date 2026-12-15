import React, { useState, useRef, useEffect, useCallback } from 'react';
import { FileText, Loader2, LocateFixed, AlertTriangle, RefreshCw, Search, X } from 'lucide-react';
import EmptyState from './EmptyState';
import { getTranscriptAutoFollowPreference } from '../utils/preferences';

function formatTime(seconds) {
  if (seconds == null || isNaN(seconds)) return '0:00';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export default function TranscriptViewer({ chunks, currentTime, onSeek, isLoading, error = '', onRetry = null }) {
  const autoFollowEnabled = getTranscriptAutoFollowPreference();
  const scrollContainerRef = useRef(null);
  const activeRef = useRef(null);
  const isProgrammaticScrollRef = useRef(false);
  const manualPauseUntilRef = useRef(0);
  const [followPaused, setFollowPaused] = useState(!autoFollowEnabled);
  const [phraseFilter, setPhraseFilter] = useState('');

  const trimmedFilter = phraseFilter.trim().toLowerCase();
  const visibleChunks = trimmedFilter
    ? chunks.filter((chunk) => String(chunk.text || '').toLowerCase().includes(trimmedFilter))
    : chunks;

  // Find the active chunk by current playback time
  const activeIndex = chunks.findIndex((chunk, i) => {
    const start = chunk.start ?? 0;
    const end = chunk.end ?? (chunks[i + 1]?.start ?? Infinity);
    return currentTime >= start && currentTime < end;
  });

  const scrollActiveIntoContainer = useCallback((behavior = 'smooth') => {
    const container = scrollContainerRef.current;
    const target = activeRef.current;
    if (!container || !target) return;

    const cRect = container.getBoundingClientRect();
    const tRect = target.getBoundingClientRect();
    const margin = 48;

    const outOfView = tRect.top < cRect.top + margin || tRect.bottom > cRect.bottom - margin;
    if (!outOfView) return;

    const targetTop =
      container.scrollTop + (tRect.top - cRect.top) - container.clientHeight / 2 + tRect.height / 2;

    isProgrammaticScrollRef.current = true;
    container.scrollTo({ top: Math.max(0, targetTop), behavior });
    window.setTimeout(() => {
      isProgrammaticScrollRef.current = false;
    }, 350);
  }, []);

  // Auto-scroll strictly within transcript container when user is not manually reading elsewhere
  useEffect(() => {
    if (activeIndex < 0) return;
    if (!autoFollowEnabled || followPaused) return;
    if (Date.now() < manualPauseUntilRef.current) return;
    scrollActiveIntoContainer('smooth');
  }, [activeIndex, autoFollowEnabled, followPaused, scrollActiveIntoContainer]);

  const handleManualScroll = () => {
    if (isProgrammaticScrollRef.current) return;
    manualPauseUntilRef.current = Date.now() + 6000;
    setFollowPaused(true);
  };

  const handleResumeFollow = () => {
    manualPauseUntilRef.current = 0;
    setFollowPaused(false);
    scrollActiveIntoContainer('smooth');
  };

  return (
    <div className="transcript-container" style={{ height: '100%' }}>
      <div className="transcript-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <FileText size={15} color="var(--color-text-muted)" />
          <span style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)' }}>Transcript</span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          {followPaused && activeIndex >= 0 && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={handleResumeFollow}
              style={{ fontSize: 'var(--text-xs)', padding: '2px 8px', height: 24, gap: 4 }}
              title="Jump back to currently playing segment"
            >
              <LocateFixed size={12} />
              Follow playback
            </button>
          )}
          {chunks.length > 0 && (
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              {trimmedFilter ? `${visibleChunks.length} / ${chunks.length} matches` : `${chunks.length} sections`}
            </span>
          )}
        </div>
      </div>

      {chunks.length > 0 && (
        <div
          style={{
            padding: 'var(--space-2) var(--space-4)',
            borderBottom: '1px solid var(--color-border-subtle)',
            display: 'flex',
            alignItems: 'center',
            gap: 'var(--space-2)',
            background: 'var(--color-bg-elevated)',
          }}
        >
          <Search size={13} color="var(--color-text-muted)" style={{ flexShrink: 0 }} />
          <input
            type="search"
            className="input"
            value={phraseFilter}
            onChange={(e) => setPhraseFilter(e.target.value)}
            placeholder="Search phrases in transcript…"
            aria-label="Search phrases in transcript"
            style={{
              height: 30,
              fontSize: 'var(--text-xs)',
              padding: '4px 8px',
              background: 'var(--color-bg-surface)',
            }}
          />
          {phraseFilter && (
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={() => setPhraseFilter('')}
              aria-label="Clear transcript search"
              title="Clear search"
            >
              <X size={13} />
            </button>
          )}
        </div>
      )}

      <div
        ref={scrollContainerRef}
        className="transcript-scroll"
        aria-label="Transcript segments"
        aria-live="polite"
        onScroll={handleManualScroll}
      >
        {isLoading && (
          <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 'var(--space-3)', padding: 'var(--space-8)', color: 'var(--color-text-muted)' }}>
            <Loader2 size={20} style={{ animation: 'spin 1s linear infinite' }} />
            <p style={{ fontSize: 'var(--text-sm)' }}>Loading transcript…</p>
          </div>
        )}

        {!isLoading && error && (
          <div style={{ padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <div className="alert alert-danger">
              <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <div className="alert-body">
                <p className="alert-title">Could not load transcript</p>
                <p className="alert-message">{error}</p>
              </div>
            </div>
            {onRetry && (
              <div>
                <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
                  <RefreshCw size={12} /> Retry Loading Transcript
                </button>
              </div>
            )}
          </div>
        )}

        {!isLoading && !error && chunks.length === 0 && (
          <EmptyState
            icon={<FileText size={20} />}
            title="No transcript yet"
            description="Transcript will appear once the recording finishes processing."
          />
        )}

        {!isLoading && !error && trimmedFilter && visibleChunks.length === 0 && (
          <EmptyState
            icon={<Search size={20} />}
            title="No matching transcript phrases"
            description={`No sections matched "${phraseFilter.trim()}".`}
          />
        )}

        {!isLoading && !error && visibleChunks.map((chunk) => {
          const origIndex = chunks.indexOf(chunk);
          const isActive = origIndex === activeIndex;
          return (
            <div
              key={chunk.chunk_id ?? origIndex}
              ref={isActive ? activeRef : null}
              className={`transcript-segment${isActive ? ' active' : ''}`}
              onClick={() => onSeek?.(chunk.start ?? 0)}
              role="button"
              tabIndex={0}
              onKeyDown={(e) => {
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onSeek?.(chunk.start ?? 0);
                }
              }}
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
