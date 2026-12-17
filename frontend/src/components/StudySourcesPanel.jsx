import React, { useEffect, useRef, useState } from 'react';
import {
  Link2,
  FileUp,
  FileText,
  StickyNote,
  Film,
  Trash2,
  CheckSquare,
  Square,
  Loader2,
  X,
  ShieldCheck,
  Play,
  AlertTriangle,
  Clock,
  CheckCircle2,
  Upload,
} from 'lucide-react';
import {
  uploadStudySource,
  createPastedStudyNote,
  deleteStudySource,
  previewMediaUrl,
  ingestMediaUrl,
  importTranscript,
  uploadMediaFile,
  getYouTubeOAuthStatus,
  getYouTubeAuthorizeUrl,
} from '../api';
import { StatusBadge } from './RecordingCard';

const STUDY_DOC_EXTS = ['.pdf', '.txt', '.md'];
const MEDIA_EXTS = ['.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v', '.mp3', '.wav', '.m4a', '.ogg', '.flac', '.aac'];
const TRANSCRIPT_EXTS = ['.srt', '.vtt', '.txt', '.json'];

function getExt(name = '') {
  const idx = name.lastIndexOf('.');
  return idx >= 0 ? name.slice(idx).toLowerCase() : '';
}

function isValidHttpUrl(str) {
  try {
    const u = new URL(str.trim());
    return u.protocol === 'http:' || u.protocol === 'https:';
  } catch (_) {
    return false;
  }
}

function formatDuration(seconds) {
  if (!seconds || seconds <= 0) return null;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export default function StudySourcesPanel({
  initialTab = 'url',
  initialDraft = null,
  replaceTarget = null,
  studySources = [],
  recordings = [],
  selectedSourceIds = [],
  selectedRecordingIds = [],
  activeRecording = null,
  sourceMode,
  setSourceMode,
  onAttachSource,
  onDetachSource,
  onReplaceSource,
  onSourcesUpdated,
  onClearReplaceTarget,
  onClose,
}) {
  const docOrMediaInputRef = useRef(null);
  const transcriptFileRef = useRef(null);
  const previewSeqRef = useRef(0);

  const [tab, setTab] = useState(initialTab);
  const [panelError, setPanelError] = useState('');

  // Tab 1: URL
  const [urlValue, setUrlValue] = useState(initialDraft?.sourceUrl || '');
  const [previewData, setPreviewData] = useState(null);
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [isSubmittingUrl, setIsSubmittingUrl] = useState(false);
  const [oauthStatus, setOauthStatus] = useState(null);

  // Tab 2: PDF / Media Upload + Paste Notes
  const [uploadPct, setUploadPct] = useState(null);
  const [isUploadingFile, setIsUploadingFile] = useState(false);
  const [noteTitle, setNoteTitle] = useState('');
  const [noteContent, setNoteContent] = useState('');
  const [isSavingNote, setIsSavingNote] = useState(false);

  // Tab 3: SRT / VTT / Paste Transcript
  const [trFile, setTrFile] = useState(null);
  const [trText, setTrText] = useState('');
  const [trTitle, setTrTitle] = useState(initialDraft?.title || '');
  const [trSourceUrl, setTrSourceUrl] = useState(initialDraft?.sourceUrl || '');
  const [trRecordingId, setTrRecordingId] = useState(initialDraft?.recordingId || '');
  const [isImportingTr, setIsImportingTr] = useState(false);

  // Tab 4: Delete tracking
  const [deletingId, setDeletingId] = useState(null);

  useEffect(() => {
    setTab(initialTab || 'url');
  }, [initialTab]);

  useEffect(() => {
    if (initialDraft) {
      if (initialDraft.sourceUrl) {
        setTrSourceUrl(initialDraft.sourceUrl);
        if (initialTab === 'url') setUrlValue(initialDraft.sourceUrl);
      }
      if (initialDraft.title) setTrTitle(initialDraft.title);
      if (initialDraft.recordingId) setTrRecordingId(initialDraft.recordingId);
    } else if (
      tab === 'transcript' &&
      !trRecordingId &&
      activeRecording &&
      (activeRecording.status === 'waiting_for_transcript' || activeRecording.status === 'failed')
    ) {
      setTrRecordingId(activeRecording.recording_id);
      if (activeRecording.source_url && !trSourceUrl) setTrSourceUrl(activeRecording.source_url);
      if (
        activeRecording.original_filename &&
        !/^https?:\/\//i.test(activeRecording.original_filename) &&
        !trTitle
      ) {
        setTrTitle(activeRecording.original_filename);
      }
    }
  }, [initialDraft, initialTab, tab, activeRecording?.recording_id, activeRecording?.status]);

  useEffect(() => {
    getYouTubeOAuthStatus()
      .then((res) => setOauthStatus(res))
      .catch(() => setOauthStatus(null));
  }, []);

  const studyEligibleRecordings = (recordings || []).filter(
    (r) =>
      r.status === 'ready' ||
      r.status === 'waiting_for_transcript' ||
      Boolean(r.source_url) ||
      ['youtube', 'ted', 'vimeo'].includes(String(r.platform || '').toLowerCase())
  );

  const attachOrReplace = async (kind, refId, extraMeta = null) => {
    if (replaceTarget && onReplaceSource) {
      await onReplaceSource(replaceTarget.kind, replaceTarget.id, kind, refId, extraMeta);
    } else if (onAttachSource) {
      await onAttachSource(kind, refId, extraMeta);
    }
  };

  const runPreview = async (rawUrl) => {
    const clean = (rawUrl || '').trim();
    if (!isValidHttpUrl(clean)) {
      setPanelError('Please enter a valid http:// or https:// URL.');
      return null;
    }
    const seq = ++previewSeqRef.current;
    setPanelError('');
    setIsPreviewing(true);
    try {
      const data = await previewMediaUrl(clean);
      if (previewSeqRef.current !== seq) return null;
      setPreviewData(data);
      return data;
    } catch (err) {
      if (previewSeqRef.current !== seq) return null;
      setPreviewData(null);
      setPanelError(err?.message || 'Could not inspect URL.');
      return null;
    } finally {
      if (previewSeqRef.current === seq) setIsPreviewing(false);
    }
  };

  useEffect(() => {
    if (tab !== 'url' || isSubmittingUrl) return undefined;
    const trimmed = urlValue.trim();
    if (!trimmed || !isValidHttpUrl(trimmed)) return undefined;
    const t = setTimeout(() => {
      runPreview(trimmed);
    }, 550);
    return () => clearTimeout(t);
  }, [urlValue, tab, isSubmittingUrl]);

  const handleUrlImport = async (embedOnly = false) => {
    const trimmed = urlValue.trim();
    if (!isValidHttpUrl(trimmed) || isSubmittingUrl) return;
    setPanelError('');
    setIsSubmittingUrl(true);
    try {
      const res = await ingestMediaUrl(trimmed, null, false, { embedOnly });
      await onSourcesUpdated?.();
      await attachOrReplace('recording', res.recording_id, {
        initialRecording: {
          recording_id: res.recording_id,
          original_filename: previewData?.title || trimmed,
          media_type: res.media_type || previewData?.media_type || 'video',
          status: res.status || 'processing',
          processing_stage: res.processing_stage || 'queued',
          stage_detail: res.stage_detail,
          progress_percent: res.progress_percent,
          source_url: trimmed,
          thumbnail_url: previewData?.thumbnail_url || null,
          platform: previewData?.platform || null,
        },
      });
      if (embedOnly || res.status === 'waiting_for_transcript') {
        setTrRecordingId(res.recording_id);
        setTrSourceUrl(trimmed);
        setTrTitle(previewData?.title || '');
        setTab('transcript');
      } else {
        setUrlValue('');
        setPreviewData(null);
      }
    } catch (err) {
      setPanelError(err?.message || 'Could not import URL into Study Mode.');
    } finally {
      setIsSubmittingUrl(false);
    }
  };

  const handleConnectGoogleOAuth = async () => {
    try {
      const data = await getYouTubeAuthorizeUrl('/study');
      if (data?.authorize_url) window.location.href = data.authorize_url;
    } catch (err) {
      setPanelError(err?.message || 'Google YouTube OAuth is not configured on this server.');
    }
  };

  const handleUnifiedFileUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const ext = getExt(file.name);
    setPanelError('');

    if (TRANSCRIPT_EXTS.includes(ext) && ext !== '.txt') {
      // Redirect SRT/VTT cleanly to transcript importer tab
      setTrFile(file);
      if (!trTitle.trim()) setTrTitle(file.name.replace(/\.[^.]+$/, ''));
      setTab('transcript');
      if (docOrMediaInputRef.current) docOrMediaInputRef.current.value = '';
      return;
    }

    if (STUDY_DOC_EXTS.includes(ext)) {
      setIsUploadingFile(true);
      setUploadPct(null);
      try {
        const created = await uploadStudySource(file);
        await onSourcesUpdated?.();
        await attachOrReplace('study_source', created.source_id);
      } catch (err) {
        setPanelError(err?.message || 'Failed to index study document.');
      } finally {
        setIsUploadingFile(false);
        if (docOrMediaInputRef.current) docOrMediaInputRef.current.value = '';
      }
      return;
    }

    if (MEDIA_EXTS.includes(ext)) {
      setIsUploadingFile(true);
      setUploadPct(0);
      try {
        const res = await uploadMediaFile(file, {
          onProgress: (p) => setUploadPct(typeof p?.percent === 'number' ? p.percent : null),
        });
        await onSourcesUpdated?.();
        await attachOrReplace('recording', res.recording_id, {
          initialRecording: {
            recording_id: res.recording_id,
            original_filename: res.original_filename || file.name,
            media_type: res.media_type,
            status: res.status || 'processing',
            processing_stage: res.processing_stage || 'upload_completed',
            stage_detail: res.stage_detail,
            progress_percent: res.progress_percent,
            stream_token: res.stream_token,
          },
        });
      } catch (err) {
        setPanelError(err?.message || 'Failed to upload video/audio file.');
      } finally {
        setIsUploadingFile(false);
        setUploadPct(null);
        if (docOrMediaInputRef.current) docOrMediaInputRef.current.value = '';
      }
      return;
    }

    setPanelError(`Unsupported file '${ext}'. Use PDF, TXT, MD, MP4, WebM, MP3, WAV, M4A, SRT, or VTT.`);
    if (docOrMediaInputRef.current) docOrMediaInputRef.current.value = '';
  };

  const handleSaveNote = async (e) => {
    e.preventDefault();
    if (!noteContent.trim() || isSavingNote) return;
    setPanelError('');
    setIsSavingNote(true);
    try {
      const created = await createPastedStudyNote(noteTitle.trim() || 'Study Notes', noteContent.trim());
      setNoteTitle('');
      setNoteContent('');
      await onSourcesUpdated?.();
      if (created?.source_id) {
        await attachOrReplace('study_source', created.source_id);
      }
    } catch (err) {
      setPanelError(err?.message || 'Failed to save pasted study note.');
    } finally {
      setIsSavingNote(false);
    }
  };

  const handleTranscriptSubmit = async (e) => {
    e.preventDefault();
    if (isImportingTr) return;
    if (!trFile && !trText.trim()) {
      setPanelError('Upload an .srt/.vtt/.txt transcript file or paste transcript text.');
      return;
    }
    if (trSourceUrl.trim() && !isValidHttpUrl(trSourceUrl.trim())) {
      setPanelError('Please enter a valid http:// or https:// video URL, or leave it blank.');
      return;
    }
    setPanelError('');
    setIsImportingTr(true);
    try {
      const res = await importTranscript({
        file: trFile,
        transcriptText: trText,
        title: trTitle,
        sourceUrl: trSourceUrl,
        recordingId: trRecordingId || null,
      });
      setTrFile(null);
      setTrText('');
      setTrTitle('');
      setTrSourceUrl('');
      setTrRecordingId('');
      await onSourcesUpdated?.();
      await attachOrReplace('recording', res.recording_id, {
        initialRecording: {
          recording_id: res.recording_id,
          original_filename: trTitle || trFile?.name || trSourceUrl || 'Imported Transcript',
          media_type: 'transcript',
          status: res.status || 'processing',
          processing_stage: res.processing_stage || 'queued',
          progress_percent: res.progress_percent,
          source_url: trSourceUrl || null,
        },
      });
    } catch (err) {
      setPanelError(err?.message || 'Transcript import failed.');
    } finally {
      setIsImportingTr(false);
    }
  };

  const handleDeleteStudyDoc = async (sourceId) => {
    setDeletingId(sourceId);
    setPanelError('');
    try {
      await deleteStudySource(sourceId);
      if (selectedSourceIds.includes(sourceId) && onDetachSource) {
        await onDetachSource('study_source', sourceId);
      }
      await onSourcesUpdated?.();
    } catch (err) {
      setPanelError(err?.message || 'Failed to delete study material.');
    } finally {
      setDeletingId(null);
    }
  };

  const showEmbedFallback = Boolean(
    previewData &&
      !previewData.supported &&
      previewData.playable &&
      (previewData.platform === 'youtube' || previewData.platform === 'ted' || previewData.platform === 'vimeo')
  );

  return (
    <div className="card card-sm study-sources-panel">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 'var(--space-3)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
          <ShieldCheck size={15} color="var(--color-accent-fg)" />
          <span style={{ fontWeight: 'var(--weight-semibold)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
            {replaceTarget ? 'Replace Learning Source' : 'Add Learning Source'}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          {replaceTarget && onClearReplaceTarget && (
            <button type="button" className="btn btn-ghost btn-xs" onClick={onClearReplaceTarget}>
              Cancel Replace
            </button>
          )}
          {onClose && (
            <button type="button" className="btn btn-ghost btn-icon btn-sm" onClick={onClose} aria-label="Close Add Learning Source panel">
              <X size={14} />
            </button>
          )}
        </div>
      </div>

      {/* Sub-tabs */}
      <div className="tabs" style={{ marginBottom: 'var(--space-3)' }}>
        {[
          { id: 'url', label: 'Video URL', Icon: Link2 },
          { id: 'upload', label: 'PDF / Video / Notes', Icon: FileUp },
          { id: 'transcript', label: 'SRT / VTT / Paste', Icon: FileText },
          { id: 'library', label: `Library (${studySources.length + studyEligibleRecordings.length})`, Icon: Film },
        ].map(({ id, label, Icon }) => (
          <button
            key={id}
            type="button"
            className={`tab-btn${tab === id ? ' active' : ''}`}
            onClick={() => {
              setPanelError('');
              setTab(id);
            }}
          >
            <Icon size={13} style={{ flexShrink: 0 }} />
            <span>{label}</span>
          </button>
        ))}
      </div>

      {/* Grounding Mode */}
      <div style={{ marginBottom: 'var(--space-3)' }}>
        <label style={{ display: 'block', fontSize: '11px', color: 'var(--color-text-muted)', marginBottom: 5 }}>
          How Study Mode AI uses attached sources
        </label>
        <div className="study-mode-pills">
          {[
            { id: 'auto', label: 'Prioritize Video & Notes + AI' },
            { id: 'sources_only', label: 'Attached Sources Only' },
            { id: 'general_only', label: 'General Knowledge Only' },
          ].map((opt) => (
            <button
              key={opt.id}
              type="button"
              className={`study-pill-btn${sourceMode === opt.id ? ' active' : ''}`}
              onClick={() => setSourceMode(opt.id)}
            >
              {opt.label}
            </button>
          ))}
        </div>
      </div>

      {panelError && (
        <div className="alert alert-danger" style={{ marginBottom: 'var(--space-3)' }}>
          <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-message">{panelError}</p>
          </div>
        </div>
      )}

      {/* TAB 1: Video / Audio URL */}
      {tab === 'url' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <div className="url-input-group">
            <input
              type="url"
              className="input"
              placeholder="Paste YouTube (watch, youtu.be, shorts), TED Talk, Vimeo, or MP4/WebM URL…"
              value={urlValue}
              onChange={(e) => setUrlValue(e.target.value)}
              disabled={isSubmittingUrl}
            />
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => runPreview(urlValue)}
              disabled={!urlValue.trim() || isPreviewing || isSubmittingUrl}
            >
              {isPreviewing ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : 'Preview'}
            </button>
          </div>

          {previewData && (
            <div className="url-preview-card" style={{ background: 'var(--color-bg-elevated)', padding: 'var(--space-2)', borderRadius: 'var(--radius-md)', border: '1px solid var(--color-border-subtle)' }}>
              {previewData.thumbnail_url && (
                <img
                  src={previewData.thumbnail_url}
                  alt={previewData.title || 'Video preview'}
                  style={{ width: 88, height: 50, objectFit: 'cover', borderRadius: 'var(--radius-sm)', flexShrink: 0 }}
                />
              )}
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 3 }}>
                  <span className="badge badge-default" style={{ fontSize: 10, textTransform: 'uppercase' }}>{previewData.platform}</span>
                  <span className={`badge ${previewData.supported ? 'badge-ready' : previewData.playable ? 'badge-processing' : 'badge-failed'}`} style={{ fontSize: 10 }}>
                    {previewData.supported ? <CheckCircle2 size={10} /> : <AlertTriangle size={10} />}
                    {previewData.state_label || (previewData.supported ? 'Transcript / Media Ready' : 'Requires Transcript')}
                  </span>
                  {previewData.duration_seconds && (
                    <span style={{ fontSize: '11px', color: 'var(--color-text-muted)', display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                      <Clock size={10} /> {formatDuration(previewData.duration_seconds)}
                    </span>
                  )}
                </div>
                <p className="truncate" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  {previewData.title || previewData.url}
                </p>
                {previewData.uploader && (
                  <p className="truncate" style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>By {previewData.uploader}</p>
                )}
              </div>
            </div>
          )}

          {previewData?.reason && (
            <div className={`alert ${previewData.playable ? 'alert-warning' : 'alert-danger'}`}>
              <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
              <div className="alert-body">
                <p className="alert-message">{previewData.reason}</p>
              </div>
            </div>
          )}

          {/* YouTube Authorized Captions (Google OAuth) */}
          {(previewData?.platform === 'youtube' || /youtu\.?be/i.test(urlValue)) && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, padding: '6px 10px', borderRadius: 'var(--radius-md)', background: 'var(--color-bg-elevated)', border: '1px solid var(--color-border-subtle)', fontSize: '11px', color: 'var(--color-text-secondary)' }}>
              {oauthStatus?.connected ? (
                <span style={{ color: 'var(--color-success)' }}>
                  Google OAuth Captions connected{oauthStatus.channel_title ? ` (${oauthStatus.channel_title})` : ''}
                </span>
              ) : oauthStatus?.oauth_configured ? (
                <>
                  <span>Own/manage this YouTube video? Pull authorized captions cleanly:</span>
                  <button type="button" className="btn btn-secondary btn-xs" onClick={handleConnectGoogleOAuth}>
                    Connect Google Account
                  </button>
                </>
              ) : (
                <span>Official Google OAuth captions work for videos you manage when OAuth is configured on the server; public videos use authorized captions/Supadata or SRT/VTT import.</span>
              )}
            </div>
          )}

          <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', justifyContent: 'flex-end' }}>
            {showEmbedFallback && (
              <>
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => handleUrlImport(true)}
                  disabled={isSubmittingUrl || !urlValue.trim()}
                >
                  {isSubmittingUrl ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : <Play size={13} />}
                  Attach Player + Import Transcript
                </button>
                <button
                  type="button"
                  className="btn btn-secondary btn-sm"
                  onClick={() => setTab('upload')}
                >
                  <Upload size={13} /> Upload Video File
                </button>
              </>
            )}

            {!showEmbedFallback && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                onClick={() => handleUrlImport(false)}
                disabled={isSubmittingUrl || !urlValue.trim() || (previewData && !previewData.supported && !previewData.playable && !oauthStatus?.connected)}
              >
                {isSubmittingUrl ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : <Link2 size={13} />}
                {isSubmittingUrl ? 'Adding Source…' : 'Add URL to Study Session'}
              </button>
            )}
          </div>
        </div>
      )}

      {/* TAB 2: Upload PDF, Video/Audio File, or Paste Notes */}
      {tab === 'upload' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <div className="study-sources-upload-row">
            <input
              ref={docOrMediaInputRef}
              type="file"
              accept=".pdf,.txt,.md,.mp4,.mov,.mkv,.webm,.avi,.m4v,.mp3,.wav,.m4a,.ogg,.flac,.aac"
              style={{ display: 'none' }}
              onChange={handleUnifiedFileUpload}
            />
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={() => docOrMediaInputRef.current?.click()}
              disabled={isUploadingFile}
            >
              {isUploadingFile ? <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> : <FileUp size={14} />}
              {isUploadingFile
                ? (uploadPct !== null ? `Uploading ${uploadPct}%…` : 'Indexing Document…')
                : 'Upload PDF / Notes / MP4 / MP3'}
            </button>
            <span style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>
              PDFs cite pages · Videos transcribe with clickable timestamps
            </span>
          </div>

          <form onSubmit={handleSaveNote} className="study-paste-note-form">
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 'var(--weight-medium)' }}>
              <StickyNote size={13} /> Paste Study Notes
            </div>
            <input
              type="text"
              className="input"
              placeholder="Note title (e.g. Data Structures Ch. 3 Notes)"
              value={noteTitle}
              onChange={(e) => setNoteTitle(e.target.value)}
            />
            <textarea
              className="input"
              rows={3}
              placeholder="Paste lecture notes, definitions, formulas, or reading excerpts…"
              value={noteContent}
              onChange={(e) => setNoteContent(e.target.value)}
            />
            <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
              <button type="submit" className="btn btn-primary btn-sm" disabled={!noteContent.trim() || isSavingNote}>
                {isSavingNote ? 'Saving…' : 'Save & Attach Notes'}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* TAB 3: SRT / VTT / Paste Transcript */}
      {tab === 'transcript' && (
        <form onSubmit={handleTranscriptSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {trRecordingId && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, padding: '6px 10px', borderRadius: 'var(--radius-md)', background: 'var(--color-accent-subtle)', border: '1px solid var(--color-border-subtle)', fontSize: '11px' }}>
              <span className="truncate" style={{ color: 'var(--color-text-primary)', fontWeight: 'var(--weight-medium)' }}>
                Updating existing recording: {trTitle || trSourceUrl || trRecordingId.slice(0, 8)}
              </span>
              <button
                type="button"
                className="btn btn-ghost btn-xs"
                onClick={() => setTrRecordingId('')}
              >
                Create new instead
              </button>
            </div>
          )}
          <input
            type="text"
            className="input"
            placeholder="Lecture / Video Title (optional)"
            value={trTitle}
            onChange={(e) => setTrTitle(e.target.value)}
            disabled={isImportingTr}
          />
          <input
            type="url"
            className="input"
            placeholder="Linked YouTube / TED URL (optional — keeps video player synced)"
            value={trSourceUrl}
            onChange={(e) => setTrSourceUrl(e.target.value)}
            disabled={isImportingTr}
          />
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <input
              ref={transcriptFileRef}
              type="file"
              accept=".srt,.vtt,.txt,.json"
              style={{ display: 'none' }}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                setTrFile(f);
                if (!trTitle.trim()) setTrTitle(f.name.replace(/\.[^.]+$/, ''));
              }}
            />
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => transcriptFileRef.current?.click()} disabled={isImportingTr}>
              <FileUp size={13} /> {trFile ? trFile.name : 'Choose .srt / .vtt / .txt file'}
            </button>
            {trFile && (
              <button type="button" className="btn btn-ghost btn-xs" onClick={() => setTrFile(null)}>
                Clear file
              </button>
            )}
          </div>
          <textarea
            className="input"
            rows={4}
            placeholder="Or paste SRT / VTT / timestamped transcript text (e.g. 00:01:15 Stack follows LIFO...)…"
            value={trText}
            onChange={(e) => setTrText(e.target.value)}
            disabled={isImportingTr}
          />
          <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
            <button type="submit" className="btn btn-primary btn-sm" disabled={isImportingTr || (!trFile && !trText.trim())}>
              {isImportingTr ? <Loader2 size={13} style={{ animation: 'spin 1s linear infinite' }} /> : <FileText size={13} />}
              {isImportingTr ? 'Importing & Indexing…' : 'Import Transcript to Study Session'}
            </button>
          </div>
        </form>
      )}

      {/* TAB 4: Saved Notes & Ready Recordings Library */}
      {tab === 'library' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <div>
            <p style={{ fontSize: '11px', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 6 }}>
              Study Documents &amp; Notes ({studySources.length})
            </p>
            {studySources.length === 0 ? (
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>No PDFs or notes uploaded yet.</p>
            ) : (
              <div className="study-source-checklist">
                {studySources.map((src) => {
                  const checked = selectedSourceIds.includes(src.source_id);
                  return (
                    <div key={src.source_id} className={`study-source-item${checked ? ' selected' : ''}`}>
                      <button
                        type="button"
                        className="study-source-toggle"
                        onClick={() => (checked ? onDetachSource?.('study_source', src.source_id) : attachOrReplace('study_source', src.source_id))}
                      >
                        {checked ? <CheckSquare size={15} color="var(--color-accent-fg)" /> : <Square size={15} />}
                        <FileText size={14} style={{ flexShrink: 0, color: 'var(--color-text-muted)' }} />
                        <div style={{ minWidth: 0, textAlign: 'left', flex: 1 }}>
                          <div className="truncate" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                            {src.title}
                          </div>
                          <div style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>
                            {src.source_type === 'pdf' ? `PDF · ${src.page_count} page(s)` : src.source_type === 'pasted_note' ? 'Pasted Note' : 'Text File'} · {src.chunk_count} chunk(s)
                          </div>
                        </div>
                      </button>
                      <button
                        type="button"
                        className="btn btn-ghost btn-icon btn-sm"
                        disabled={deletingId === src.source_id}
                        onClick={() => handleDeleteStudyDoc(src.source_id)}
                        aria-label={`Delete ${src.title}`}
                        title="Delete permanently"
                      >
                        {deletingId === src.source_id ? <Loader2 size={12} style={{ animation: 'spin 1s linear infinite' }} /> : <Trash2 size={12} />}
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          <div>
            <p style={{ fontSize: '11px', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em', marginBottom: 6 }}>
              EchoTrace Videos &amp; Transcripts ({studyEligibleRecordings.length})
            </p>
            {studyEligibleRecordings.length === 0 ? (
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>No video/transcript recordings yet.</p>
            ) : (
              <div className="study-source-checklist">
                {studyEligibleRecordings.map((rec) => {
                  const checked = selectedRecordingIds.includes(rec.recording_id);
                  const needsTranscript = rec.status !== 'ready';
                  return (
                    <div key={rec.recording_id} className={`study-source-item${checked ? ' selected' : ''}`}>
                      <button
                        type="button"
                        className="study-source-toggle"
                        onClick={() => (checked ? onDetachSource?.('recording', rec.recording_id) : attachOrReplace('recording', rec.recording_id, { initialRecording: rec }))}
                      >
                        {checked ? <CheckSquare size={15} color="var(--color-accent-fg)" /> : <Square size={15} />}
                        <Film size={14} style={{ flexShrink: 0, color: 'var(--color-text-muted)' }} />
                        <div style={{ minWidth: 0, textAlign: 'left', flex: 1 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <span className="truncate" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)', maxWidth: 200 }}>
                              {rec.original_filename}
                            </span>
                            <StatusBadge status={rec.status} processingStage={rec.processing_stage} />
                          </div>
                          <div style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>
                            {rec.platform || rec.media_type} · {rec.chunk_count ? `${rec.chunk_count} sections` : needsTranscript ? 'Transcript needed' : 'Ready'}
                          </div>
                        </div>
                      </button>
                      {needsTranscript && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-xs"
                          style={{ flexShrink: 0 }}
                          onClick={() => {
                            setTrRecordingId(rec.recording_id);
                            setTrSourceUrl(rec.source_url || '');
                            setTrTitle(/^https?:\/\//i.test(rec.original_filename || '') ? '' : rec.original_filename || '');
                            setTab('transcript');
                          }}
                        >
                          Import Transcript
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
