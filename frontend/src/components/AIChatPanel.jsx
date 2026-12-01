import React, { useState, useRef, useEffect } from 'react';
import { Sparkles, Send, Loader2, MessageSquare, ChevronRight } from 'lucide-react';
import { askRAGQuestion } from '../api';
import EmptyState from './EmptyState';

function formatTime(seconds) {
  if (seconds == null || isNaN(seconds)) return '0:00';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
  return `${m}:${String(s).padStart(2,'0')}`;
}

export default function AIChatPanel({ activeRecordingId, onSeek }) {
  const [query, setQuery] = useState('');
  const [history, setHistory] = useState([]);
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState('');
  const textareaRef = useRef(null);
  const historyEndRef = useRef(null);

  // Reset chat history and error when switching between recordings
  useEffect(() => {
    setHistory([]);
    setError('');
  }, [activeRecordingId]);

  // Auto-scroll to latest answer
  useEffect(() => {
    historyEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [history, isLoading]);

  // Auto-resize textarea
  const adjustHeight = () => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 120)}px`;
  };

  const handleSubmit = async () => {
    const q = query.trim();
    if (!q || isLoading) return;
    if (!activeRecordingId) {
      setError('Select a recording before asking a question.');
      return;
    }

    setError('');
    setIsLoading(true);
    const userTurn = { role: 'user', text: q };
    setHistory(prev => [...prev, userTurn]);
    setQuery('');
    if (textareaRef.current) textareaRef.current.style.height = 'auto';

    try {
      const result = await askRAGQuestion(q, activeRecordingId, 5);
      const sources = result.sources || result.evidence || [];
      const assistantTurn = {
        role: 'assistant',
        answer: result.answer,
        hasEvidence: result.has_evidence !== false,
        evidence: sources
      };
      setHistory(prev => [...prev, assistantTurn]);
    } catch (err) {
      setError(err.message || 'Failed to get an answer. Please try again.');
      setHistory(prev => prev.slice(0, -1)); // remove optimistic user turn on hard failure
    } finally {
      setIsLoading(false);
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
      <div className="chat-panel-header">
        <div className="chat-panel-header-icon">
          <Sparkles size={14} />
        </div>
        <div>
          <p style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)' }}>Ask AI</p>
          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Evidence-grounded answers from the recording</p>
        </div>
      </div>

      {/* Chat history */}
      <div className="chat-history">
        {history.length === 0 && !isLoading && (
          <EmptyState
            icon={<MessageSquare size={18} />}
            title="Ask anything about this recording"
            description="Answers are grounded in the transcript with clickable timestamps."
          />
        )}

        {history.map((turn, i) => (
          <div key={i} className="animate-fade-up">
            {turn.role === 'user' && (
              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <div style={{
                  background: 'var(--color-accent-subtle)',
                  border: '1px solid var(--color-accent-border)',
                  borderRadius: 'var(--radius-lg) var(--radius-lg) var(--radius-sm) var(--radius-lg)',
                  padding: 'var(--space-2) var(--space-4)',
                  maxWidth: '80%',
                  fontSize: 'var(--text-sm)',
                  color: 'var(--color-text-primary)',
                  lineHeight: 'var(--leading-relaxed)',
                }}>
                  {turn.text}
                </div>
              </div>
            )}

            {turn.role === 'assistant' && (
              <div className="chat-answer-block">
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-1)' }}>
                    <p className="chat-answer-label">Answer</p>
                    {!turn.hasEvidence && (
                      <span className="badge badge-processing" style={{ fontSize: '10px' }}>
                        Unsupported by recording evidence
                      </span>
                    )}
                  </div>
                  <p className="chat-answer-text">{turn.answer}</p>
                </div>

                {turn.evidence && turn.evidence.length > 0 && (
                  <div>
                    <p className="chat-answer-label">Citations & Evidence ({turn.evidence.length})</p>
                    <div className="evidence-list">
                      {turn.evidence.map((ev, j) => {
                        const matchPct = ev.score != null
                          ? Math.round(ev.score * 100)
                          : (ev.distance != null ? Math.round(Math.max(0, 1 - ev.distance) * 100) : null);
                        const tsLabel = ev.timestamp_range || (ev.start != null ? `${formatTime(ev.start)}${ev.end != null ? ` – ${formatTime(ev.end)}` : ''}` : null);

                        return (
                          <div key={j} className="evidence-card">
                            <p className="evidence-quote">"{ev.text}"</p>
                            <div className="evidence-meta">
                              {ev.start != null && (
                                <button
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
                                <span style={{ fontSize: '10px', color: 'var(--color-text-disabled)', marginLeft: 'auto' }}>
                                  {matchPct}% similarity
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

        {isLoading && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', color: 'var(--color-text-muted)', fontSize: 'var(--text-sm)' }}>
            <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />
            Thinking…
          </div>
        )}

        {error && (
          <div style={{ padding: 'var(--space-3)', background: 'var(--color-danger-subtle)', border: '1px solid var(--color-danger-border)', borderRadius: 'var(--radius-md)', fontSize: 'var(--text-xs)', color: 'var(--color-danger)' }}>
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
          onChange={e => { setQuery(e.target.value); adjustHeight(); }}
          onKeyDown={handleKeyDown}
          disabled={isLoading || !activeRecordingId}
          rows={1}
          aria-label="Question input"
        />
        <button
          className="btn btn-primary btn-icon"
          style={{ width: 36, height: 36, flexShrink: 0 }}
          onClick={handleSubmit}
          disabled={isLoading || !query.trim() || !activeRecordingId}
          aria-label="Submit question"
        >
          {isLoading
            ? <Loader2 size={16} style={{ animation: 'spin 1s linear infinite' }} />
            : <Send size={16} />}
        </button>
      </div>
    </div>
  );
}
