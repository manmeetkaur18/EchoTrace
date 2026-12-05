import React, { useState, useRef, useEffect, useCallback } from 'react';
import { Sparkles, Send, Loader2, MessageSquare, ChevronRight, Trash2, Clock, RefreshCw } from 'lucide-react';
import {
  askRAGQuestion,
  getRAGHistory,
  deleteRAGHistoryItem,
  clearRecordingRAGHistory,
} from '../api';
import EmptyState from './EmptyState';
import MarkdownRenderer from './MarkdownRenderer';
import ConfirmDialog from './ConfirmDialog';

function formatTime(seconds) {
  if (seconds == null || isNaN(seconds)) return '0:00';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatHistoryDate(unixSeconds) {
  if (!unixSeconds || isNaN(unixSeconds)) return '';
  try {
    const d = new Date(unixSeconds * 1000);
    return d.toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch (_) {
    return '';
  }
}

export default function AIChatPanel({ activeRecordingId, onSeek }) {
  const [query, setQuery] = useState('');
  const [history, setHistory] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [isHistoryLoading, setIsHistoryLoading] = useState(false);
  const [historyLoadError, setHistoryLoadError] = useState('');
  const [error, setError] = useState('');
  const [deletingId, setDeletingId] = useState(null);
  const [isClearing, setIsClearing] = useState(false);
  const [showClearConfirm, setShowClearConfirm] = useState(false);

  const textareaRef = useRef(null);
  const historyEndRef = useRef(null);
  const activeRecordingRef = useRef(activeRecordingId);

  useEffect(() => {
    activeRecordingRef.current = activeRecordingId;
  }, [activeRecordingId]);

  const loadHistory = useCallback(async (recordingId) => {
    if (!recordingId) {
      setHistory([]);
      setHistoryLoadError('');
      setIsHistoryLoading(false);
      return;
    }

    setIsHistoryLoading(true);
    setHistoryLoadError('');

    try {
      const data = await getRAGHistory(recordingId, 200, 0);
      if (activeRecordingRef.current !== recordingId) return;

      const mapped = (data.items || []).map((item) => ({
        id: item.id,
        historyId: item.id,
        recordingId: item.recording_id,
        question: item.question,
        answer: item.answer,
        hasEvidence: item.has_evidence !== false,
        evidence: item.evidence || [],
        createdAt: item.created_at,
        pending: false,
        historyError: '',
      }));
      setHistory(mapped);
    } catch (err) {
      if (activeRecordingRef.current !== recordingId) return;
      setHistory([]);
      setHistoryLoadError(err.message || 'Failed to load Q&A history.');
    } finally {
      if (activeRecordingRef.current === recordingId) {
        setIsHistoryLoading(false);
      }
    }
  }, []);

  // Load isolated persistent history whenever activeRecordingId changes
  useEffect(() => {
    setHistory([]);
    setError('');
    setHistoryLoadError('');
    setDeletingId(null);
    setShowClearConfirm(false);

    if (activeRecordingId) {
      loadHistory(activeRecordingId);
    }
  }, [activeRecordingId, loadHistory]);

  useEffect(() => {
    historyEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [history, isLoading]);

  const adjustHeight = () => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = Math.min(el.scrollHeight, 120) + 'px';
  };

  const handleSubmit = async () => {
    const q = query.trim();
    if (!q || isLoading) return;
    if (!activeRecordingId) {
      setError('Select a recording before asking a question.');
      return;
    }

    const targetRecordingId = activeRecordingId;
    const tempId = `pending-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

    setError('');
    setIsLoading(true);
    setHistory((prev) => [
      ...prev,
      {
        id: tempId,
        historyId: null,
        recordingId: targetRecordingId,
        question: q,
        answer: '',
        hasEvidence: true,
        evidence: [],
        createdAt: null,
        pending: true,
        historyError: '',
      },
    ]);
    setQuery('');
    if (textareaRef.current) textareaRef.current.style.height = 'auto';

    try {
      const result = await askRAGQuestion(q, targetRecordingId, 5);
      if (activeRecordingRef.current !== targetRecordingId) return;

      const sources = result.sources || result.evidence || [];
      const resolvedId = result.history_id || tempId;
      setHistory((prev) =>
        prev.map((turn) =>
          turn.id === tempId
            ? {
                id: resolvedId,
                historyId: result.history_id || null,
                recordingId: targetRecordingId,
                question: result.query || q,
                answer: result.answer,
                hasEvidence: result.has_evidence !== false,
                evidence: sources,
                createdAt: result.created_at || Date.now() / 1000,
                pending: false,
                historyError:
                  result.history_saved === false
                    ? result.history_error || 'Answer was generated, but saving to history failed.'
                    : '',
              }
            : turn
        )
      );
    } catch (err) {
      if (activeRecordingRef.current !== targetRecordingId) return;
      setError(err.message || 'Failed to get an answer. Please try again.');
      setHistory((prev) => prev.filter((turn) => turn.id !== tempId));
    } finally {
      if (activeRecordingRef.current === targetRecordingId) {
        setIsLoading(false);
      }
    }
  };

  const handleDeleteEntry = async (turn) => {
    if (!turn.historyId || deletingId === turn.historyId || isClearing) return;
    setError('');
    setDeletingId(turn.historyId);

    try {
      await deleteRAGHistoryItem(turn.historyId);
      setHistory((prev) => prev.filter((item) => item.id !== turn.id));
    } catch (err) {
      setError(err.message || 'Failed to delete Q&A entry.');
    } finally {
      setDeletingId(null);
    }
  };

  const handleClearHistory = async () => {
    if (!activeRecordingId || isClearing) return;
    const targetRecordingId = activeRecordingId;
    setError('');
    setIsClearing(true);

    try {
      await clearRecordingRAGHistory(targetRecordingId);
      if (activeRecordingRef.current === targetRecordingId) {
        setHistory([]);
        setShowClearConfirm(false);
      }
    } catch (err) {
      setError(err.message || 'Failed to clear Q&A history.');
    } finally {
      setIsClearing(false);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  return (
    <div className="chat-panel" style={{ height: '100%' }}>
      {/* Header */}
      <div className="chat-panel-header" style={{ justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <div className="chat-panel-header-icon">
            <Sparkles size={14} />
          </div>
          <div>
            <p style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)' }}>Ask AI</p>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Evidence-grounded answers from the recording
            </p>
          </div>
        </div>

        {activeRecordingId && history.length > 0 && (
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setShowClearConfirm(true)}
            disabled={isLoading || isClearing}
            title="Clear saved Q&A history for this recording"
            aria-label="Clear Q&A history"
            style={{
              display: 'inline-flex',
              alignItems: 'center',
              gap: '4px',
              color: 'var(--color-text-muted)',
              fontSize: 'var(--text-xs)',
            }}
          >
            <Trash2 size={13} />
            Clear history
          </button>
        )}
      </div>

      {/* Chat history */}
      <div className="chat-history">
        {isHistoryLoading && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              gap: 'var(--space-2)',
              padding: 'var(--space-6)',
              color: 'var(--color-text-muted)',
              fontSize: 'var(--text-sm)',
            }}
          >
            <Loader2 size={15} style={{ animation: 'spin 1s linear infinite' }} />
            Loading saved Q&amp;A history…
          </div>
        )}

        {!isHistoryLoading && historyLoadError && (
          <div
            style={{
              padding: 'var(--space-3)',
              background: 'var(--color-danger-subtle)',
              border: '1px solid var(--color-danger-border)',
              borderRadius: 'var(--radius-md)',
              fontSize: 'var(--text-xs)',
              color: 'var(--color-danger)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 'var(--space-2)',
            }}
          >
            <span>{historyLoadError}</span>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => loadHistory(activeRecordingId)}
              style={{ display: 'inline-flex', alignItems: 'center', gap: '4px', flexShrink: 0 }}
            >
              <RefreshCw size={12} />
              Retry
            </button>
          </div>
        )}

        {!isHistoryLoading && !historyLoadError && history.length === 0 && !isLoading && (
          <EmptyState
            icon={<MessageSquare size={18} />}
            title="Ask anything about this recording"
            description="Questions and answers are saved per recording with clickable evidence timestamps."
          />
        )}

        {history.map((turn) => (
          <div key={turn.id} className="animate-fade-up" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            {/* User question bubble */}
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <div
                style={{
                  background: 'var(--color-accent-subtle)',
                  border: '1px solid var(--color-accent-border)',
                  borderRadius: 'var(--radius-lg) var(--radius-lg) var(--radius-sm) var(--radius-lg)',
                  padding: 'var(--space-2) var(--space-4)',
                  maxWidth: '90%',
                  fontSize: 'var(--text-sm)',
                  color: 'var(--color-text-primary)',
                  lineHeight: 'var(--leading-relaxed)',
                  overflowWrap: 'anywhere',
                }}
              >
                {turn.question}
              </div>
            </div>

            {/* Pending state or Persisted Answer block */}
            {turn.pending ? (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                  color: 'var(--color-text-muted)',
                  fontSize: 'var(--text-sm)',
                }}
              >
                <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />
                Thinking…
              </div>
            ) : (
              <div className="chat-answer-block">
                <div>
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      gap: 'var(--space-2)',
                      marginBottom: 'var(--space-1)',
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                      <p className="chat-answer-label" style={{ margin: 0 }}>Answer</p>
                      {turn.createdAt && (
                        <span
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: '3px',
                            fontSize: '11px',
                            color: 'var(--color-text-muted)',
                          }}
                          title={new Date(turn.createdAt * 1000).toLocaleString()}
                        >
                          <Clock size={10} />
                          {formatHistoryDate(turn.createdAt)}
                        </span>
                      )}
                      {!turn.hasEvidence && (
                        <span className="badge badge-processing" style={{ fontSize: '10px' }}>
                          Unsupported by recording evidence
                        </span>
                      )}
                    </div>

                    {turn.historyId && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-icon"
                        onClick={() => handleDeleteEntry(turn)}
                        disabled={deletingId === turn.historyId || isClearing}
                        title="Delete this Q&A item"
                        aria-label="Delete Q&A entry"
                        style={{
                          width: 24,
                          height: 24,
                          color: 'var(--color-text-muted)',
                          flexShrink: 0,
                        }}
                      >
                        {deletingId === turn.historyId ? (
                          <Loader2 size={12} style={{ animation: 'spin 1s linear infinite' }} />
                        ) : (
                          <Trash2 size={12} />
                        )}
                      </button>
                    )}
                  </div>

                  <MarkdownRenderer content={turn.answer} />

                  {turn.historyError && (
                    <p
                      style={{
                        marginTop: 'var(--space-2)',
                        fontSize: 'var(--text-xs)',
                        color: 'var(--color-warning, #b45309)',
                      }}
                    >
                      {turn.historyError}
                    </p>
                  )}
                </div>

                {turn.evidence && turn.evidence.length > 0 && (
                  <div>
                    <p className="chat-answer-label">Citations &amp; Evidence ({turn.evidence.length})</p>
                    <div className="evidence-list">
                      {turn.evidence.map((ev, j) => {
                        const matchPct =
                          ev.score != null
                            ? Math.round(ev.score * 100)
                            : ev.distance != null
                            ? Math.round(Math.max(0, 1 - ev.distance) * 100)
                            : null;
                        const tsLabel =
                          ev.timestamp_range ||
                          (ev.start != null
                            ? `${formatTime(ev.start)}${ev.end != null ? ` – ${formatTime(ev.end)}` : ''}`
                            : null);

                        return (
                          <div key={ev.chunk_id || j} className="evidence-card">
                            <p className="evidence-quote">"{ev.text}"</p>
                            <div className="evidence-meta">
                              {ev.start != null && (
                                <button
                                  type="button"
                                  className="ts-pill"
                                  onClick={() => onSeek?.(ev.start)}
                                  title={`Seek to ${tsLabel}`}
                                  aria-label={`Seek to timestamp ${tsLabel}`}
                                >
                                  <ChevronRight size={9} />
                                  {tsLabel}
                                </button>
                              )}
                              {matchPct != null && (
                                <span
                                  style={{
                                    fontSize: '10px',
                                    color: 'var(--color-text-disabled)',
                                    marginLeft: 'auto',
                                  }}
                                  title="How closely this excerpt matches your question"
                                >
                                  {matchPct}% match
                                </span>
                              )}
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        ))}

        {error && (
          <div
            style={{
              padding: 'var(--space-3)',
              background: 'var(--color-danger-subtle)',
              border: '1px solid var(--color-danger-border)',
              borderRadius: 'var(--radius-md)',
              fontSize: 'var(--text-xs)',
              color: 'var(--color-danger)',
            }}
          >
            {error}
          </div>
        )}

        <div ref={historyEndRef} />
      </div>

      {/* Input area */}
      <div className="chat-input-area">
        <textarea
          ref={textareaRef}
          className="input chat-textarea"
          placeholder={activeRecordingId ? 'Ask a question about this recording…' : 'Select a recording first…'}
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            adjustHeight();
          }}
          onKeyDown={handleKeyDown}
          disabled={isLoading || isHistoryLoading || !activeRecordingId}
          rows={1}
          aria-label="Question input"
        />
        <button
          type="button"
          className="btn btn-primary btn-icon"
          style={{ width: 36, height: 36, flexShrink: 0 }}
          onClick={handleSubmit}
          disabled={isLoading || isHistoryLoading || !query.trim() || !activeRecordingId}
          aria-label="Submit question"
        >
          {isLoading ? <Loader2 size={16} style={{ animation: 'spin 1s linear infinite' }} /> : <Send size={16} />}
        </button>
      </div>

      <ConfirmDialog
        open={showClearConfirm}
        title="Clear Q&A History"
        message="Are you sure you want to delete all saved questions and answers for this recording? The recording, transcript, and timestamps will not be affected."
        confirmLabel={isClearing ? 'Clearing…' : 'Clear History'}
        confirmVariant="btn-danger"
        onConfirm={handleClearHistory}
        onCancel={() => {
          if (!isClearing) setShowClearConfirm(false);
        }}
      />
    </div>
  );
}
