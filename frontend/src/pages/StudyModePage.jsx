import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import {
  GraduationCap,
  Send,
  Loader2,
  Trash2,
  BookOpen,
  FileText,
  Sparkles,
  Plus,
  AlertTriangle,
  Film,
  GitBranch,
  CheckCircle2,
  RefreshCw,
  X,
  Play,
  Upload,
  ExternalLink,
} from 'lucide-react';
import MarkdownRenderer from '../components/MarkdownRenderer';
import DiagramPanel from '../components/DiagramPanel';
import StudyReferencesPanel from '../components/StudyReferencesPanel';
import StudySourcesPanel from '../components/StudySourcesPanel';
import MediaPlayer from '../components/MediaPlayer';
import TranscriptViewer from '../components/TranscriptViewer';
import { StatusBadge, STAGE_LABELS } from '../components/RecordingCard';
import ConfirmDialog from '../components/ConfirmDialog';
import EmptyState from '../components/EmptyState';
import {
  askStudyQuestion,
  attachStudySessionSource,
  clearStudyHistory,
  deleteStudyHistoryItem,
  detachStudySessionSource,
  getRecordingStatus,
  getRecordingTranscript,
  getStudyHistory,
  getStudySessionSources,
  listStudySources,
  replaceStudySessionSource,
} from '../api';

const SUBJECT_OPTIONS = [
  { id: 'auto', label: 'Auto-Detect Subject' },
  { id: 'mathematics', label: 'Mathematics' },
  { id: 'biology', label: 'Biology' },
  { id: 'computer_science', label: 'Computer Science' },
  { id: 'engineering', label: 'Engineering & Automation' },
  { id: 'physics_chemistry', label: 'Physics & Chemistry' },
  { id: 'general', label: 'General Studies' },
];

const SUBJECT_LABELS = {
  mathematics: 'Mathematics',
  biology: 'Biology',
  computer_science: 'Computer Science',
  engineering: 'Engineering',
  physics_chemistry: 'Physics & Chemistry',
  general: 'General Studies',
};

const GENERAL_STARTERS = [
  'State and prove Pythagoras theorem.',
  'Explain photosynthesis in detail with a diagram.',
  'Draw a flowchart for binary search.',
  'Explain the working of a PLC with a block diagram.',
  "Explain Newton's second law in two sentences.",
  'Give references for DNA replication.',
  'Give me five practice questions on probability.',
];

const VIDEO_STARTERS = [
  'Summarize this lecture briefly.',
  'Create exam notes from this video.',
  'Give me five MCQs from this lecture.',
  'Explain the main concept in simple language.',
  'Explain the topic with a flowchart.',
  'What did the instructor explain at 00:30?',
];

const QUICK_MODIFIERS = [
  { label: 'Briefly', append: ' briefly' },
  { label: 'In 2 sentences', append: ' in two sentences' },
  { label: 'Simple language', append: ' in simple language' },
  { label: 'Exam notes', append: ' create exam notes' },
  { label: '5 MCQs', append: ' give me five MCQs' },
  { label: 'Step by step', append: ' step by step' },
  { label: 'With flowchart', append: ' with a flowchart' },
  { label: 'Find references', append: ' with academic references' },
];

function formatMessageTime(unixSeconds) {
  if (!unixSeconds || isNaN(unixSeconds)) return '';
  try {
    return new Date(unixSeconds * 1000).toLocaleString([], {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
    });
  } catch (_) {
    return '';
  }
}

export default function StudyModePage({ recordings = [], onRefreshRecordings }) {
  const navigate = useNavigate();
  const [searchParams, setSearchParams] = useSearchParams();
  const [messages, setMessages] = useState([]);
  const [isLoadingHistory, setIsLoadingHistory] = useState(true);
  const [query, setQuery] = useState('');
  const [subject, setSubject] = useState('auto');
  const [sourceMode, setSourceMode] = useState('auto');
  const [referenceMode, setReferenceMode] = useState('auto');
  const [isAsking, setIsAsking] = useState(false);
  const [error, setError] = useState('');
  const [errorStatus, setErrorStatus] = useState(null);

  const [studySources, setStudySources] = useState([]);
  const [attachedStudySources, setAttachedStudySources] = useState([]);
  const [attachedRecordings, setAttachedRecordings] = useState([]);
  const [activeVideoId, setActiveVideoId] = useState(null);
  const [transcriptMap, setTranscriptMap] = useState({});
  const [loadingTranscriptId, setLoadingTranscriptId] = useState(null);
  const [currentPlaybackTime, setCurrentPlaybackTime] = useState(0);

  const [showSourcesPanel, setShowSourcesPanel] = useState(false);
  const [sourcesPanelTab, setSourcesPanelTab] = useState('url');
  const [sourcesPanelDraft, setSourcesPanelDraft] = useState(null);
  const [replaceTarget, setReplaceTarget] = useState(null);

  const [rightPanelTab, setRightPanelTab] = useState('transcript'); // 'transcript' | 'diagram'
  const [activeDiagramMsgId, setActiveDiagramMsgId] = useState(null);
  const [showClearConfirm, setShowClearConfirm] = useState(false);
  const [isClearing, setIsClearing] = useState(false);

  const playerRef = useRef(null);
  const textareaRef = useRef(null);
  const bottomRef = useRef(null);
  const transcriptVersionRef = useRef({});
  const isAskingRef = useRef(false);

  const selectedSourceIds = useMemo(
    () => attachedStudySources.map((s) => s.source_id),
    [attachedStudySources]
  );
  const selectedRecordingIds = useMemo(
    () => attachedRecordings.map((r) => r.recording_id),
    [attachedRecordings]
  );

  const activeRecording = useMemo(() => {
    if (!attachedRecordings.length) return null;
    return (
      attachedRecordings.find((r) => r.recording_id === activeVideoId) ||
      attachedRecordings[attachedRecordings.length - 1]
    );
  }, [attachedRecordings, activeVideoId]);

  const refreshSources = useCallback(async () => {
    try {
      const [allRes, sessionRes] = await Promise.all([
        listStudySources().catch(() => ({ items: [] })),
        getStudySessionSources('default').catch(() => ({ study_sources: [], recordings: [] })),
      ]);
      setStudySources(allRes.items || []);
      setAttachedStudySources(sessionRes.study_sources || []);
      const recs = sessionRes.recordings || [];
      setAttachedRecordings(recs);
      setActiveVideoId((prev) => {
        if (prev && recs.some((r) => r.recording_id === prev)) return prev;
        return recs.length ? recs[recs.length - 1].recording_id : null;
      });
      onRefreshRecordings?.();
    } catch (_) {}
  }, [onRefreshRecordings]);

  const loadStudySession = useCallback(async () => {
    setIsLoadingHistory(true);
    try {
      const [hist, allRes, sessRes] = await Promise.all([
        getStudyHistory('default', 100, 0),
        listStudySources().catch(() => ({ items: [] })),
        getStudySessionSources('default').catch(() => ({ study_sources: [], recordings: [] })),
      ]);
      const items = hist.items || [];
      setMessages(items);
      setStudySources(allRes.items || []);
      setAttachedStudySources(sessRes.study_sources || []);
      const recs = sessRes.recordings || [];
      setAttachedRecordings(recs);
      if (recs.length) {
        setActiveVideoId(recs[recs.length - 1].recording_id);
      }
      const lastWithDiagram = [...items].reverse().find((m) => m.diagram && m.diagram.type && m.diagram.type !== 'none');
      if (lastWithDiagram) {
        setActiveDiagramMsgId(lastWithDiagram.id);
      }
    } catch (err) {
      setError(err?.message || 'Could not load Study Mode session.');
    } finally {
      setIsLoadingHistory(false);
    }
  }, []);

  useEffect(() => {
    loadStudySession();
  }, [loadStudySession]);

  // Auto-attach a recording when navigated via /study?recording=<id>
  useEffect(() => {
    const requestedRecId = (searchParams.get('recording') || '').trim();
    if (!requestedRecId) return;
    let active = true;
    (async () => {
      try {
        await attachStudySessionSource('recording', requestedRecId, 'default');
        if (!active) return;
        setActiveVideoId(requestedRecId);
        setRightPanelTab('transcript');
        await refreshSources();
      } catch (err) {
        if (active) setError(err?.message || 'Could not attach selected recording to Study Mode.');
      } finally {
        if (active) setSearchParams({}, { replace: true });
      }
    })();
    return () => {
      active = false;
    };
  }, [searchParams, setSearchParams, refreshSources]);

  // Poll any active processing recordings attached to Study Mode
  const hasActiveProcessingVideo = attachedRecordings.some(
    (r) => r.status === 'processing' || r.status === 'uploaded'
  );
  useEffect(() => {
    if (!hasActiveProcessingVideo) return undefined;
    const poll = async () => {
      const activeIds = attachedRecordings
        .filter((r) => r.status === 'processing' || r.status === 'uploaded')
        .map((r) => r.recording_id);
      for (const rid of activeIds) {
        try {
          const st = await getRecordingStatus(rid);
          setAttachedRecordings((prev) =>
            prev.map((item) => (item.recording_id === rid ? { ...item, ...st } : item))
          );
          if (st.status === 'ready' || st.status === 'waiting_for_transcript' || st.status === 'failed') {
            onRefreshRecordings?.();
          }
        } catch (_) {}
      }
    };
    const timer = setInterval(poll, 2500);
    return () => clearInterval(timer);
  }, [hasActiveProcessingVideo, attachedRecordings]);

  // Automatically fetch transcript segments when active recording becomes ready or re-indexed
  useEffect(() => {
    const rid = activeRecording?.recording_id;
    if (!rid) return;
    if (activeRecording?.status !== 'ready') {
      if (transcriptVersionRef.current[rid]) {
        delete transcriptVersionRef.current[rid];
      }
      return;
    }
    const versionKey = `${activeRecording?.chunk_count ?? ''}:${activeRecording?.updated_at ?? ''}`;
    if (transcriptMap[rid] && transcriptVersionRef.current[rid] === versionKey) return;

    let cancelled = false;
    setLoadingTranscriptId(rid);
    getRecordingTranscript(rid)
      .then((data) => {
        if (!cancelled) {
          transcriptVersionRef.current[rid] = versionKey;
          setTranscriptMap((prev) => ({ ...prev, [rid]: data.chunks || [] }));
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setLoadingTranscriptId(null);
      });
    return () => {
      cancelled = true;
    };
  }, [activeRecording?.recording_id, activeRecording?.status, activeRecording?.chunk_count, activeRecording?.updated_at, transcriptMap]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages.length, isAsking]);

  const activeDiagramMessage = useMemo(() => {
    if (activeDiagramMsgId) {
      const found = messages.find((m) => m.id === activeDiagramMsgId && m.diagram && m.diagram.type !== 'none');
      if (found) return found;
    }
    return [...messages].reverse().find((m) => m.diagram && m.diagram.type && m.diagram.type !== 'none') || null;
  }, [messages, activeDiagramMsgId]);

  const hasDiagramPanel = Boolean(activeDiagramMessage?.diagram?.code);
  const hasVideoPanel = Boolean(activeRecording);
  const hasSideColumn = hasVideoPanel || hasDiagramPanel || showSourcesPanel;
  const attachedCount = attachedStudySources.length + attachedRecordings.length;

  useEffect(() => {
    if (!hasVideoPanel && hasDiagramPanel) {
      setRightPanelTab('diagram');
    } else if (hasVideoPanel && !hasDiagramPanel) {
      setRightPanelTab('transcript');
    }
  }, [hasVideoPanel, hasDiagramPanel]);

  const handleAttachSource = async (kind, refId, extraMeta = null) => {
    await attachStudySessionSource(kind, refId, 'default');
    if (kind === 'recording') {
      if (extraMeta?.initialRecording) {
        setAttachedRecordings((prev) => {
          const exists = prev.some((r) => r.recording_id === refId);
          return exists ? prev : [...prev, extraMeta.initialRecording];
        });
      }
      setActiveVideoId(refId);
      setRightPanelTab('transcript');
    }
    await refreshSources();
  };

  const handleDetachSource = async (kind, refId) => {
    await detachStudySessionSource(kind, refId, 'default');
    if (kind === 'recording' && activeVideoId === refId) {
      setActiveVideoId(null);
    }
    await refreshSources();
  };

  const handleReplaceSource = async (oldKind, oldRefId, newKind, newRefId) => {
    await replaceStudySessionSource(oldKind, oldRefId, newKind, newRefId, 'default');
    setReplaceTarget(null);
    if (newKind === 'recording') {
      setActiveVideoId(newRefId);
    }
    await refreshSources();
  };

  const openTranscriptImporterForVideo = (rec) => {
    setSourcesPanelTab('transcript');
    setSourcesPanelDraft({
      recordingId: rec.recording_id,
      sourceUrl: rec.source_url || '',
      title: /^https?:\/\//i.test(rec.original_filename || '') ? '' : rec.original_filename || '',
    });
    setShowSourcesPanel(true);
  };

  const adjustHeight = () => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 136)}px`;
  };

  const handleSubmit = async (overrideQuery = null) => {
    const cleanQ = (typeof overrideQuery === 'string' ? overrideQuery : query).trim();
    if (!cleanQ || isAsking || isAskingRef.current) return;

    isAskingRef.current = true;
    setError('');
    setErrorStatus(null);
    setIsAsking(true);
    const pendingId = `pending-${Date.now()}`;
    setMessages((prev) => [
      ...prev,
      {
        id: pendingId,
        question: cleanQ,
        answer: '',
        subject,
        diagram: { type: 'none' },
        source_citations: [],
        references: { status: 'not_requested', items: [] },
        origin_breakdown: {},
        pending: true,
      },
    ]);
    if (typeof overrideQuery !== 'string') {
      setQuery('');
      if (textareaRef.current) textareaRef.current.style.height = 'auto';
    }

    try {
      const includeRefsParam =
        referenceMode === 'always' ? true : referenceMode === 'off' ? false : null;

      const res = await askStudyQuestion({
        query: cleanQ,
        subject,
        sourceIds: selectedSourceIds,
        recordingIds: selectedRecordingIds,
        sourceMode,
        includeReferences: includeRefsParam,
        sessionId: 'default',
      });

      setMessages((prev) =>
        prev.map((m) => (m.id === pendingId ? { ...res, pending: false } : m))
      );
      if (res.diagram && res.diagram.type && res.diagram.type !== 'none' && res.diagram.code) {
        setActiveDiagramMsgId(res.id);
        setRightPanelTab('diagram');
      }
    } catch (err) {
      setMessages((prev) => prev.filter((m) => m.id !== pendingId));
      setErrorStatus(err?.status || null);
      setError(err?.message || 'Failed to get an answer. Please try again.');
    } finally {
      isAskingRef.current = false;
      setIsAsking(false);
    }
  };

  const handleSeekRecording = (recId, startSeconds) => {
    if (recId && recId !== activeVideoId) {
      setActiveVideoId(recId);
    }
    const sec = Number(startSeconds);
    if (!isNaN(sec) && sec >= 0) {
      setTimeout(() => {
        playerRef.current?.seekTo(sec);
      }, 60);
    }
  };

  const handleClearConversation = async () => {
    setIsClearing(true);
    try {
      await clearStudyHistory('default');
      setMessages([]);
      setActiveDiagramMsgId(null);
      setError('');
    } catch (err) {
      setError(err?.message || 'Failed to clear conversation.');
    } finally {
      setIsClearing(false);
      setShowClearConfirm(false);
    }
  };

  const handleDeleteTurn = async (msgId) => {
    try {
      await deleteStudyHistoryItem(msgId);
      setMessages((prev) => prev.filter((m) => m.id !== msgId));
      if (activeDiagramMsgId === msgId) setActiveDiagramMsgId(null);
    } catch (err) {
      setError(err?.message || 'Could not delete message.');
    }
  };

  const applyModifierChip = (suffix) => {
    setQuery((prev) => {
      const trimmed = prev.trim();
      return trimmed ? `${trimmed}${suffix}` : suffix.trim();
    });
    textareaRef.current?.focus();
  };

  const readyAttachedRecordings = useMemo(
    () => attachedRecordings.filter((r) => r.status === 'ready'),
    [attachedRecordings]
  );
  const isTranscriptBlockedOnly = Boolean(
    sourceMode !== 'general_only' &&
      attachedRecordings.length > 0 &&
      attachedStudySources.length === 0 &&
      readyAttachedRecordings.length === 0
  );
  const starterPrompts = readyAttachedRecordings.length > 0 ? VIDEO_STARTERS : GENERAL_STARTERS;
  const activeChunks = activeRecording ? transcriptMap[activeRecording.recording_id] || [] : [];

  return (
    <div className="page-content study-page">
      {/* Study Mode Heading & Controls */}
      <div className="study-topbar">
        <div className="study-heading-group">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <span className="study-heading-icon" aria-hidden="true">
              <GraduationCap size={18} />
            </span>
            <h1 style={{ fontSize: 'var(--text-2xl)', fontWeight: 'var(--weight-bold)', color: 'var(--color-text-primary)', margin: 0 }}>
              Study Mode
            </h1>
            <span className="badge badge-accent" style={{ fontSize: '11px' }}>
              Video &amp; STEM Tutor
            </span>
          </div>
          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginTop: 4 }}>
            Learn from educational YouTube/video links, TED talks, PDFs, SRT/VTT transcripts, or ask any academic question directly with math notation and diagrams.
          </p>
        </div>

        <div className="study-toolbar-controls">
          <label className="study-control-item" aria-label="Subject selector">
            <span className="study-control-label">Subject</span>
            <select className="select" value={subject} onChange={(e) => setSubject(e.target.value)}>
              {SUBJECT_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {opt.label}
                </option>
              ))}
            </select>
          </label>

          <label className="study-control-item" aria-label="References preference">
            <span className="study-control-label">References</span>
            <select className="select" value={referenceMode} onChange={(e) => setReferenceMode(e.target.value)}>
              <option value="auto">Auto (When Asked)</option>
              <option value="always">Always Attach</option>
              <option value="off">Off</option>
            </select>
          </label>

          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => {
              setReplaceTarget(null);
              setSourcesPanelDraft(null);
              setSourcesPanelTab('url');
              setShowSourcesPanel((v) => !v);
            }}
          >
            <Plus size={14} />
            <span>Add Learning Source{attachedCount > 0 ? ` (${attachedCount})` : ''}</span>
          </button>

          {messages.length > 0 && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => setShowClearConfirm(true)}
              title="Clear Study Mode conversation"
            >
              <Trash2 size={14} />
              <span>Clear</span>
            </button>
          )}
        </div>
      </div>

      {/* Attached Learning Sources Strip */}
      {attachedCount > 0 && (
        <div className="study-attached-strip" aria-label="Attached learning sources">
          {attachedRecordings.map((rec) => {
            const isSelected = activeRecording?.recording_id === rec.recording_id;
            return (
              <div
                key={`rec-${rec.recording_id}`}
                className={`study-attached-chip${isSelected ? ' active' : ''}`}
              >
                <button
                  type="button"
                  className="study-chip-main"
                  onClick={() => {
                    setActiveVideoId(rec.recording_id);
                    setRightPanelTab('transcript');
                  }}
                  title={rec.original_filename}
                >
                  <Film size={12} color="var(--color-accent-fg)" style={{ flexShrink: 0 }} />
                  <span className="truncate">{rec.original_filename}</span>
                  <StatusBadge status={rec.status} processingStage={rec.processing_stage} />
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-icon btn-xs"
                  title="Replace this video source"
                  aria-label={`Replace ${rec.original_filename}`}
                  onClick={() => {
                    setReplaceTarget({ kind: 'recording', id: rec.recording_id });
                    setSourcesPanelTab('url');
                    setShowSourcesPanel(true);
                  }}
                >
                  <RefreshCw size={11} />
                </button>
                <button
                  type="button"
                  className="btn btn-ghost btn-icon btn-xs"
                  title="Remove from study session"
                  aria-label={`Remove ${rec.original_filename}`}
                  onClick={() => handleDetachSource('recording', rec.recording_id)}
                >
                  <X size={11} />
                </button>
              </div>
            );
          })}

          {attachedStudySources.map((src) => (
            <div key={`src-${src.source_id}`} className="study-attached-chip">
              <div className="study-chip-main" title={src.title}>
                <FileText size={12} color="var(--color-accent-fg)" style={{ flexShrink: 0 }} />
                <span className="truncate">{src.title}</span>
                <span className="badge badge-ready" style={{ fontSize: '10px', padding: '1px 6px' }}>
                  {src.source_type === 'pdf' ? `${src.page_count}p PDF` : 'Notes'}
                </span>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-icon btn-xs"
                title="Replace this document source"
                onClick={() => {
                  setReplaceTarget({ kind: 'study_source', id: src.source_id });
                  setSourcesPanelTab('upload');
                  setShowSourcesPanel(true);
                }}
              >
                <RefreshCw size={11} />
              </button>
              <button
                type="button"
                className="btn btn-ghost btn-icon btn-xs"
                title="Remove from study session"
                onClick={() => handleDetachSource('study_source', src.source_id)}
              >
                <X size={11} />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Main Responsive Workspace Grid */}
      <div className={`study-workspace-grid${hasSideColumn ? ' has-side-panel' : ''}`}>
        {/* AI Study Assistant Column */}
        <div className="study-main-col">
          {error && (
            <div className={`alert ${errorStatus === 429 ? 'alert-warning' : 'alert-danger'}`}>
              <AlertTriangle size={16} style={{ flexShrink: 0, marginTop: 2 }} />
              <div className="alert-body">
                <p className="alert-message">{error}</p>
              </div>
            </div>
          )}

          <div className="card study-chat-card">
            <div className="study-chat-scroll">
              {isLoadingHistory ? (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 'var(--space-10)', gap: 8, color: 'var(--color-text-muted)' }}>
                  <Loader2 size={16} style={{ animation: 'spin 1s linear infinite' }} />
                  <span>Loading Study Mode session…</span>
                </div>
              ) : messages.length === 0 ? (
                <div style={{ padding: 'var(--space-5) var(--space-3)' }}>
                  <EmptyState
                    icon={<GraduationCap size={26} />}
                    title={
                      isTranscriptBlockedOnly
                        ? 'Transcript Required for Recording-Based Study'
                        : readyAttachedRecordings.length > 0
                          ? 'Ask questions grounded in your attached lecture'
                          : 'Ask any academic question or add a video/PDF learning source'
                    }
                    description={
                      isTranscriptBlockedOnly
                        ? 'The attached video preview is ready, but transcript-grounded summaries, MCQs, search, and timestamp Q&A are locked until you import an .srt / .vtt / pasted transcript (or switch to General Knowledge Only).'
                        : readyAttachedRecordings.length > 0
                          ? 'Summarize the lecture, build exam notes, generate MCQs, ask about specific timestamps, or visualize ideas as flowcharts.'
                          : 'Get theorem proofs in LaTeX, labeled biology diagrams, CS flowcharts, PLC block diagrams, or attach a YouTube/TED/Vimeo/MP4 video, PDF, or SRT/VTT transcript.'
                    }
                  />
                  {isTranscriptBlockedOnly ? (
                    <div style={{ display: 'flex', justifyContent: 'center', gap: 'var(--space-2)', flexWrap: 'wrap', marginTop: 'var(--space-3)' }}>
                      {activeRecording && (
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          onClick={() => openTranscriptImporterForVideo(activeRecording)}
                        >
                          <FileText size={13} /> Paste / Upload SRT / VTT
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setSourceMode('general_only')}
                      >
                        Switch to General Knowledge Only
                      </button>
                    </div>
                  ) : (
                    <div className="study-starters-grid">
                      {starterPrompts.map((starter) => (
                        <button
                          key={starter}
                          type="button"
                          className="study-starter-btn"
                          onClick={() => handleSubmit(starter)}
                          disabled={isAsking}
                        >
                          <Sparkles size={13} color="var(--color-accent-fg)" style={{ flexShrink: 0 }} />
                          <span>{starter}</span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
                <div className="study-messages-list">
                  {messages.map((turn) => {
                    const hasDiag = Boolean(turn.diagram && turn.diagram.type && turn.diagram.type !== 'none' && turn.diagram.code);
                    const isDiagramSelected = activeDiagramMessage?.id === turn.id;
                    const origin = turn.origin_breakdown || {};
                    const citations = Array.isArray(turn.source_citations) ? turn.source_citations : [];

                    return (
                      <div key={turn.id} className="study-turn-block">
                        <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                          <div className="chat-bubble-user" style={{ maxWidth: '88%' }}>
                            {turn.question}
                          </div>
                        </div>

                        {turn.pending ? (
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--color-text-secondary)', fontSize: 'var(--text-sm)', padding: 'var(--space-2) 0' }}>
                            <Loader2 size={14} style={{ animation: 'spin 1s linear infinite', color: 'var(--color-accent)' }} />
                            <span>Analyzing sources and preparing study answer…</span>
                          </div>
                        ) : (
                          <div className="study-answer-card">
                            <div className="study-answer-meta-row">
                              <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                                <span className="badge badge-accent" style={{ fontSize: '11px', padding: '2px 8px' }}>
                                  {SUBJECT_LABELS[turn.subject] || 'Academic Tutor'}
                                </span>

                                {origin.used_sources && (
                                  <span className="badge badge-ready" style={{ fontSize: '11px', padding: '2px 8px' }}>
                                    <CheckCircle2 size={11} />
                                    Grounded in Video / Notes
                                  </span>
                                )}

                                {origin.used_general_knowledge && (
                                  <span className="badge badge-neutral" style={{ fontSize: '11px', padding: '2px 8px' }}>
                                    General AI Knowledge
                                  </span>
                                )}

                                {origin.used_external_references && (
                                  <span className="badge badge-info" style={{ fontSize: '11px', padding: '2px 8px' }}>
                                    <BookOpen size={11} />
                                    Verified References
                                  </span>
                                )}

                                {turn.created_at && (
                                  <span style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>
                                    {formatMessageTime(turn.created_at)}
                                  </span>
                                )}
                              </div>

                              <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                                {hasDiag && (
                                  <button
                                    type="button"
                                    className={`btn btn-xs ${isDiagramSelected && rightPanelTab === 'diagram' ? 'btn-primary' : 'btn-secondary'}`}
                                    onClick={() => {
                                      setActiveDiagramMsgId(turn.id);
                                      setRightPanelTab('diagram');
                                    }}
                                  >
                                    <GitBranch size={12} />
                                    View Diagram
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="btn btn-ghost btn-icon btn-sm"
                                  onClick={() => handleDeleteTurn(turn.id)}
                                  aria-label="Delete study turn"
                                  title="Delete message"
                                >
                                  <Trash2 size={12} />
                                </button>
                              </div>
                            </div>

                            <MarkdownRenderer content={turn.answer} />

                            {/* Source Citations (Seek Video Player directly OR show PDF Page) */}
                            {citations.length > 0 && (
                              <div className="study-citations-section">
                                <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-secondary)', marginBottom: 6 }}>
                                  Evidence &amp; Study Material Citations ({citations.length})
                                </p>
                                <div className="study-citations-grid">
                                  {citations.map((cit, idx) => (
                                    <div key={`${cit.title}-${idx}`} className="study-citation-chip">
                                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
                                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: '11px', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                                          {cit.recording_id ? <Film size={12} color="var(--color-accent-fg)" /> : <FileText size={12} color="var(--color-accent-fg)" />}
                                          {cit.title}
                                        </span>
                                        {cit.recording_id ? (
                                          <button
                                            type="button"
                                            className="btn btn-secondary btn-xs"
                                            onClick={() => handleSeekRecording(cit.recording_id, cit.start)}
                                            title="Seek video player to this timestamp"
                                          >
                                            <Play size={10} />
                                            {cit.timestamp_range || cit.section_label}
                                          </button>
                                        ) : (
                                          <span className="badge badge-neutral" style={{ fontSize: '10px', padding: '1px 6px' }}>
                                            {cit.section_label}
                                          </span>
                                        )}
                                      </div>
                                      {cit.excerpt && (
                                        <p style={{ fontSize: '11px', color: 'var(--color-text-muted)', marginTop: 4, lineHeight: 1.45 }}>
                                          “{cit.excerpt}{cit.excerpt.length >= 310 ? '…' : ''}”
                                        </p>
                                      )}
                                    </div>
                                  ))}
                                </div>
                              </div>
                            )}

                            <StudyReferencesPanel references={turn.references} />
                          </div>
                        )}
                      </div>
                    );
                  })}
                  <div ref={bottomRef} />
                </div>
              )}
            </div>

            {/* Quick Modifiers & Follow-up Input */}
            <div className="study-composer-wrap">
              {isTranscriptBlockedOnly && messages.length > 0 && (
                <div className="alert alert-warning" style={{ padding: '6px 10px', marginBottom: 4, display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6 }}>
                  <span style={{ fontSize: '11px' }}>
                    <strong>Transcript Required:</strong> Attached video has no transcript yet. Import .srt/.vtt/text to unlock video Q&amp;A.
                  </span>
                  {activeRecording && (
                    <button
                      type="button"
                      className="btn btn-primary btn-xs"
                      onClick={() => openTranscriptImporterForVideo(activeRecording)}
                    >
                      Import Transcript
                    </button>
                  )}
                </div>
              )}
              <div className="study-modifier-bar" aria-label="Quick answer modifiers">
                {QUICK_MODIFIERS.map((chip) => (
                  <button
                    key={chip.label}
                    type="button"
                    className="study-modifier-chip"
                    onClick={() => applyModifierChip(chip.append)}
                    disabled={isAsking}
                  >
                    + {chip.label}
                  </button>
                ))}
              </div>

              <div className="chat-input-area" style={{ borderTop: 'none', padding: 0 }}>
                <textarea
                  ref={textareaRef}
                  rows={1}
                  className="input chat-textarea"
                  placeholder={
                    attachedRecordings.length > 0
                      ? 'Ask about this video (e.g. "Summarize briefly", "Give 5 MCQs", "What did the speaker say at 01:15?")…'
                      : 'Ask any study question or follow-up…'
                  }
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    adjustHeight();
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !e.shiftKey) {
                      e.preventDefault();
                      handleSubmit();
                    }
                  }}
                  disabled={isAsking}
                />
                <button
                  type="button"
                  className="btn btn-primary btn-icon"
                  style={{ width: 38, height: 38, flexShrink: 0 }}
                  onClick={() => handleSubmit()}
                  disabled={!query.trim() || isAsking}
                  aria-label="Send study question"
                >
                  {isAsking ? <Loader2 size={15} style={{ animation: 'spin 1s linear infinite' }} /> : <Send size={15} />}
                </button>
              </div>
            </div>
          </div>
        </div>

        {/* Side Column: Add Learning Source + Video Player + Transcript + Diagram */}
        {hasSideColumn && (
          <div className="study-side-col">
            {showSourcesPanel && (
              <StudySourcesPanel
                initialTab={sourcesPanelTab}
                initialDraft={sourcesPanelDraft}
                replaceTarget={replaceTarget}
                studySources={studySources}
                recordings={recordings}
                selectedSourceIds={selectedSourceIds}
                selectedRecordingIds={selectedRecordingIds}
                activeRecording={activeRecording}
                sourceMode={sourceMode}
                setSourceMode={setSourceMode}
                onAttachSource={handleAttachSource}
                onDetachSource={handleDetachSource}
                onReplaceSource={handleReplaceSource}
                onSourcesUpdated={refreshSources}
                onClearReplaceTarget={() => setReplaceTarget(null)}
                onClose={() => {
                  setShowSourcesPanel(false);
                  setReplaceTarget(null);
                }}
              />
            )}

            {hasVideoPanel && (
              <div className="card card-sm study-video-panel">
                <MediaPlayer
                  ref={playerRef}
                  recording={activeRecording}
                  onTimeUpdate={setCurrentPlaybackTime}
                />

                {/* Video State / Restriction Banners (Section 8 explicit states) */}
                {activeRecording.status === 'processing' && (
                  <div style={{ marginTop: 'var(--space-2)', display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: '11px', color: 'var(--color-text-secondary)' }}>
                      <span>
                        {activeRecording.stage_detail ||
                          STAGE_LABELS[activeRecording.processing_stage] ||
                          'Processing source…'}
                      </span>
                      {typeof activeRecording.progress_percent === 'number' && (
                        <span>{activeRecording.progress_percent}%</span>
                      )}
                    </div>
                    <div style={{ width: '100%', height: 5, borderRadius: 999, background: 'var(--color-border-subtle)', overflow: 'hidden' }}>
                      <div
                        style={{
                          width: `${Math.max(5, Math.min(100, activeRecording.progress_percent || 15))}%`,
                          height: '100%',
                          background: 'var(--color-accent)',
                        }}
                      />
                    </div>
                  </div>
                )}

                {activeRecording.status === 'waiting_for_transcript' && (
                  <div className="alert alert-warning" style={{ marginTop: 'var(--space-2)', flexDirection: 'column', gap: 'var(--space-2)' }}>
                    <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                      <FileText size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                      <div className="alert-body">
                        <p className="alert-title">Video Playable — Transcript Required</p>
                        <p className="alert-message">
                          {activeRecording.error_message ||
                            'You can watch this video here. Import an .srt/.vtt transcript, paste text, or upload authorized media to unlock transcript search and timestamped Q&A.'}
                        </p>
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-xs"
                        onClick={() => openTranscriptImporterForVideo(activeRecording)}
                      >
                        <FileText size={12} /> Paste / Upload SRT / VTT
                      </button>
                      <button
                        type="button"
                        className="btn btn-secondary btn-xs"
                        onClick={() => {
                          setSourcesPanelTab('upload');
                          setShowSourcesPanel(true);
                        }}
                      >
                        <Upload size={12} /> Upload Study File / Media
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        onClick={() => navigate(`/recordings/${activeRecording.recording_id}`)}
                      >
                        <ExternalLink size={12} /> Recording Workspace
                      </button>
                    </div>
                  </div>
                )}

                {activeRecording.status === 'failed' && (
                  <div className="alert alert-danger" style={{ marginTop: 'var(--space-2)', flexDirection: 'column', gap: 'var(--space-2)' }}>
                    <div style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                      <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
                      <div className="alert-body">
                        <p className="alert-title">
                          {activeRecording.source_url ? 'Download Blocked — Transcript Required' : 'Processing Failed'}
                        </p>
                        <p className="alert-message">{activeRecording.error_message || 'Source processing failed.'}</p>
                      </div>
                    </div>
                    <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-xs"
                        onClick={() => openTranscriptImporterForVideo(activeRecording)}
                      >
                        <FileText size={12} /> Import Transcript Instead
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-xs"
                        onClick={() => navigate(`/recordings/${activeRecording.recording_id}`)}
                      >
                        <ExternalLink size={12} /> Recording Workspace
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}

            {/* Switcher if both Video Transcript and Diagram are present */}
            {hasVideoPanel && hasDiagramPanel && (
              <div className="tabs" style={{ marginBottom: 0 }}>
                <button
                  type="button"
                  className={`tab-btn${rightPanelTab === 'transcript' ? ' active' : ''}`}
                  onClick={() => setRightPanelTab('transcript')}
                >
                  <FileText size={13} /> Transcript ({activeChunks.length})
                </button>
                <button
                  type="button"
                  className={`tab-btn${rightPanelTab === 'diagram' ? ' active' : ''}`}
                  onClick={() => setRightPanelTab('diagram')}
                >
                  <GitBranch size={13} /> Diagram
                </button>
              </div>
            )}

            {/* Active Diagram Panel */}
            {hasDiagramPanel && (!hasVideoPanel || rightPanelTab === 'diagram') && (
              <DiagramPanel diagram={activeDiagramMessage.diagram} />
            )}

            {/* Active Transcript Viewer (when recording ready) */}
            {hasVideoPanel &&
              activeRecording.status === 'ready' &&
              (!hasDiagramPanel || rightPanelTab === 'transcript') && (
                <div className="card card-sm study-transcript-card">
                  <TranscriptViewer
                    chunks={activeChunks}
                    currentTime={currentPlaybackTime}
                    onSeek={(sec) => playerRef.current?.seekTo(sec)}
                    isLoading={loadingTranscriptId === activeRecording.recording_id}
                  />
                </div>
              )}
          </div>
        )}
      </div>

      <ConfirmDialog
        open={showClearConfirm}
        title="Clear Study Conversation"
        message="This clears your Study Mode questions and answers for this session. Your attached videos, PDFs, and notes remain attached."
        confirmLabel={isClearing ? 'Clearing…' : 'Clear Conversation'}
        confirmVariant="btn-danger"
        onConfirm={handleClearConversation}
        onCancel={() => {
          if (!isClearing) setShowClearConfirm(false);
        }}
      />
    </div>
  );
}
