import React, { useState, useRef, useEffect } from 'react';
import {
  Upload,
  Link2,
  X,
  Loader2,
  AlertTriangle,
  FileAudio,
  FileVideo,
  FileText,
  Globe,
  CheckCircle2,
  ShieldAlert,
  Clock,
  RefreshCw,
  Info,
  Play,
} from 'lucide-react';
import { uploadMediaFile, ingestMediaUrl, previewMediaUrl, importTranscript, getYouTubeOAuthStatus, getYouTubeAuthorizeUrl } from '../api';
import { useToast } from '../contexts/ToastContext';

const VIDEO_EXTENSIONS = ['.mp4', '.mov', '.mkv', '.webm', '.avi', '.m4v'];
const AUDIO_EXTENSIONS = ['.mp3', '.wav', '.m4a', '.ogg', '.flac', '.aac'];
const TRANSCRIPT_EXTENSIONS = ['.srt', '.vtt', '.txt', '.json'];
const ALLOWED_EXTENSIONS = [...VIDEO_EXTENSIONS, ...AUDIO_EXTENSIONS];
const DEFAULT_MAX_SIZE_MB = (() => {
  const envVal = Number(import.meta.env.VITE_MAX_UPLOAD_SIZE_MB);
  return Number.isFinite(envVal) && envVal >= 1 ? Math.floor(envVal) : 1024;
})();
const DEFAULT_MAX_URL_SIZE_MB = 600;
const DEFAULT_MAX_DURATION_SECONDS = 10800; // 3 hours

function readMediaFileDurationSeconds(file, cancelRef = null) {
  return new Promise((resolve) => {
    if (!file || typeof document === 'undefined' || typeof URL === 'undefined' || !URL.createObjectURL) {
      resolve(null);
      return;
    }
    const ext = getFileExtension(file.name);
    const isVideo = VIDEO_EXTENSIONS.includes(ext) || file.type?.startsWith('video');
    const el = document.createElement(isVideo ? 'video' : 'audio');
    const objUrl = URL.createObjectURL(file);
    let settled = false;
    const finish = (val) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      URL.revokeObjectURL(objUrl);
      el.removeAttribute('src');
      if (cancelRef) cancelRef.current = null;
      resolve(val);
    };
    if (cancelRef) {
      cancelRef.current = () => finish(null);
    }
    const timer = setTimeout(() => finish(null), 1500);
    el.preload = 'metadata';
    el.onloadedmetadata = () => {
      const dur = el.duration;
      finish(typeof dur === 'number' && Number.isFinite(dur) && dur > 0 ? dur : null);
    };
    el.onerror = () => finish(null);
    el.src = objUrl;
  });
}

function formatUploadSpeed(bytesPerSec) {
  if (!bytesPerSec || !Number.isFinite(bytesPerSec) || bytesPerSec <= 0) return '';
  const mbps = bytesPerSec / (1024 * 1024);
  return mbps >= 1 ? `${mbps.toFixed(1)} MB/s` : `${(bytesPerSec / 1024).toFixed(0)} KB/s`;
}

function formatEta(seconds) {
  if (!seconds || !Number.isFinite(seconds) || seconds <= 0) return '';
  const s = Math.ceil(seconds);
  if (s < 60) return `${s}s left`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  return `${m}m ${rem}s left`;
}

function getFileExtension(filename) {
  if (!filename || typeof filename !== 'string') return '';
  const idx = filename.lastIndexOf('.');
  return idx !== -1 ? filename.slice(idx).toLowerCase() : '';
}

function isValidHttpUrl(urlStr) {
  try {
    const parsed = new URL(urlStr.trim());
    return parsed.protocol === 'http:' || parsed.protocol === 'https:';
  } catch {
    return false;
  }
}

function guessQuickHint(urlStr) {
  try {
    const parsed = new URL(urlStr.trim());
    const path = parsed.pathname.toLowerCase();
    const host = parsed.hostname.replace(/^www\./, '').toLowerCase();
    if (path.endsWith('.rss') || path.endsWith('.xml') || path.endsWith('/feed') || path.includes('/podcast')) {
      return 'rss';
    }
    if (['.mp4', '.webm', '.mp3', '.wav', '.m4a', '.ogg', '.flac'].some(ext => path.endsWith(ext))) {
      return 'direct';
    }
    if (path.endsWith('.m3u8') || path.endsWith('.mpd')) {
      return 'stream';
    }
    if (host === 'youtube.com' || host === 'youtu.be' || host.endsWith('.youtube.com')) {
      return 'youtube';
    }
    return 'web';
  } catch {
    return null;
  }
}

function formatDuration(seconds) {
  if (!seconds || isNaN(seconds) || seconds <= 0) return null;
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

export default function UploadDialog({
  open,
  initialTab = 'file',
  initialDraft = null,
  maxUploadSizeMb = null,
  maxDurationSeconds = null,
  maxUrlDownloadSizeMb = null,
  onClose,
  onUploadSuccess,
}) {
  const maxSizeMb =
    typeof maxUploadSizeMb === 'number' && Number.isFinite(maxUploadSizeMb) && maxUploadSizeMb >= 1
      ? Math.floor(maxUploadSizeMb)
      : DEFAULT_MAX_SIZE_MB;
  const maxSizeBytes = maxSizeMb * 1024 * 1024;
  const maxDurationSec =
    typeof maxDurationSeconds === 'number' && Number.isFinite(maxDurationSeconds) && maxDurationSeconds >= 60
      ? Math.floor(maxDurationSeconds)
      : DEFAULT_MAX_DURATION_SECONDS;
  const maxUrlSizeMb =
    typeof maxUrlDownloadSizeMb === 'number' && Number.isFinite(maxUrlDownloadSizeMb) && maxUrlDownloadSizeMb >= 50
      ? Math.floor(maxUrlDownloadSizeMb)
      : DEFAULT_MAX_URL_SIZE_MB;
  const maxDurationHoursLabel =
    maxDurationSec % 3600 === 0
      ? `${maxDurationSec / 3600} hrs`
      : `${Math.round(maxDurationSec / 60)} mins`;

  const normalizeTab = (t) => (t === 'url' || t === 'transcript' ? t : 'file');
  const [tab, setTab] = useState(normalizeTab(initialTab));
  const [isDragging, setIsDragging] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [fileError, setFileError] = useState('');
  const [uploadProgress, setUploadProgress] = useState(null);

  // URL import state
  const [urlValue, setUrlValue] = useState('');
  const [episodeValue, setEpisodeValue] = useState('');
  const [youtubeOauthToken, setYoutubeOauthToken] = useState('');
  const [oauthStatus, setOauthStatus] = useState(null);
  const [urlError, setUrlError] = useState('');
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [previewData, setPreviewData] = useState(null);
  const [isUploading, setIsUploading] = useState(false);

  // Transcript import state
  const [transcriptText, setTranscriptText] = useState('');
  const [transcriptFile, setTranscriptFile] = useState(null);
  const [transcriptTitle, setTranscriptTitle] = useState('');
  const [transcriptSourceUrl, setTranscriptSourceUrl] = useState('');
  const [transcriptThumbnailUrl, setTranscriptThumbnailUrl] = useState('');
  const [transcriptRecordingId, setTranscriptRecordingId] = useState(null);
  const [transcriptError, setTranscriptError] = useState('');

  const fileInputRef = useRef(null);
  const transcriptFileInputRef = useRef(null);
  const abortControllerRef = useRef(null);
  const cancelProbeRef = useRef(null);
  const previewRequestIdRef = useRef(0);
  const lastPreviewKeyRef = useRef('');
  const { addToast } = useToast();

  useEffect(() => {
    if (open) {
      setTab(normalizeTab(initialTab));
      setTranscriptRecordingId(initialDraft?.recordingId || null);
      setTranscriptThumbnailUrl(initialDraft?.thumbnailUrl || '');
      if (initialDraft?.sourceUrl) {
        setTranscriptSourceUrl(initialDraft.sourceUrl);
      }
      if (initialDraft?.title) {
        setTranscriptTitle(initialDraft.title);
      }
      getYouTubeOAuthStatus()
        .then((statusData) => setOauthStatus(statusData))
        .catch(() => setOauthStatus(null));
    }
  }, [open, initialTab, initialDraft]);

  const runUrlPreview = async (targetUrl, targetEpisode = '') => {
    const trimmedUrl = (targetUrl || '').trim();
    const cleanEpisode = (targetEpisode || '').trim();
    const requestKey = `${trimmedUrl}||${cleanEpisode}`;
    const reqId = ++previewRequestIdRef.current;
    lastPreviewKeyRef.current = requestKey;

    setUrlError('');
    setPreviewData(null);
    setIsPreviewing(true);
    try {
      const data = await previewMediaUrl(trimmedUrl, cleanEpisode || null);
      if (previewRequestIdRef.current !== reqId) return null;
      setPreviewData(data);
      if (!data.supported && data.reason) {
        setUrlError(data.reason);
      }
      return data;
    } catch (err) {
      if (previewRequestIdRef.current !== reqId) return null;
      setUrlError(err.message || 'Could not inspect URL.');
      return null;
    } finally {
      if (previewRequestIdRef.current === reqId) {
        setIsPreviewing(false);
      }
    }
  };

  useEffect(() => {
    if (!open || tab !== 'url' || isUploading) return undefined;
    const trimmed = urlValue.trim();
    const cleanEpisode = episodeValue.trim();
    if (!trimmed || !isValidHttpUrl(trimmed)) return undefined;

    const requestKey = `${trimmed}||${cleanEpisode}`;
    if (requestKey === lastPreviewKeyRef.current) return undefined;

    const timer = setTimeout(() => {
      runUrlPreview(trimmed, cleanEpisode);
    }, 550);
    return () => clearTimeout(timer);
  }, [open, tab, urlValue, episodeValue, isUploading]);

  if (!open) return null;

  const reset = () => {
    abortControllerRef.current = null;
    previewRequestIdRef.current += 1;
    lastPreviewKeyRef.current = '';
    setSelectedFile(null);
    setFileError('');
    setUploadProgress(null);
    setUrlValue('');
    setEpisodeValue('');
    setYoutubeOauthToken('');
    setUrlError('');
    setPreviewData(null);
    setIsPreviewing(false);
    setIsUploading(false);
    setTranscriptText('');
    setTranscriptFile(null);
    setTranscriptTitle('');
    setTranscriptSourceUrl('');
    setTranscriptThumbnailUrl('');
    setTranscriptRecordingId(null);
    setTranscriptError('');
    setTab(normalizeTab(initialTab));
  };

  const handleClose = () => {
    if (isUploading) return;
    reset();
    onClose();
  };

  const switchTab = (nextTab) => {
    if (isUploading) return;
    if (nextTab !== 'url') {
      previewRequestIdRef.current += 1;
      setIsPreviewing(false);
    }
    setTab(nextTab);
  };

  const validateFile = (file) => {
    if (!file) return 'Please select a file to upload.';
    const ext = getFileExtension(file.name);

    if (!ext || !ALLOWED_EXTENSIONS.includes(ext)) {
      return `Unsupported format '${ext || 'unknown'}'. Supported formats: MP4, MOV, MKV, WebM, AVI, M4V video, and MP3, WAV, M4A, OGG, FLAC, AAC audio.`;
    }
    if (file.size > maxSizeBytes) {
      const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
      return `File size (${sizeMb} MB) exceeds the ${maxSizeMb} MB upload limit.`;
    }
    if (file.size === 0) {
      return 'The selected file is empty (0 bytes).';
    }
    return null;
  };

  const selectFile = async (file) => {
    cancelProbeRef.current?.();
    const err = validateFile(file);
    if (err) {
      setFileError(err);
      setSelectedFile(null);
      return;
    }
    setFileError('');
    setUploadProgress(null);
    setSelectedFile(file);

    const probedDuration = await readMediaFileDurationSeconds(file, cancelProbeRef);
    if (probedDuration !== null && probedDuration > maxDurationSec) {
      setFileError(
        `Video duration (${formatDuration(probedDuration)}) exceeds the maximum allowed limit of ${maxDurationHoursLabel} (${maxDurationSec.toLocaleString()} seconds).`
      );
      setSelectedFile(null);
    }
  };

  const onDrop = (e) => {
    e.preventDefault();
    setIsDragging(false);
    if (isUploading) return;
    const file = e.dataTransfer.files?.[0];
    if (file) selectFile(file);
  };

  const handleCancelUpload = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
  };

  const handleFileSubmit = async () => {
    if (!selectedFile || isUploading) return;
    cancelProbeRef.current?.();
    const controller = new AbortController();
    abortControllerRef.current = controller;
    setIsUploading(true);
    setFileError('');
    setUploadProgress({
      loaded: 0,
      total: selectedFile.size,
      percent: 0,
      phase: 'uploading',
      bytesPerSecond: 0,
      etaSeconds: null,
    });
    try {
      const result = await uploadMediaFile(selectedFile, {
        signal: controller.signal,
        onProgress: (prog) => setUploadProgress(prog),
      });
      setUploadProgress({
        loaded: selectedFile.size,
        total: selectedFile.size,
        percent: 100,
        phase: 'upload_completed',
        bytesPerSecond: 0,
        etaSeconds: 0,
      });
      addToast(`Upload completed for ${selectedFile.name}. Background processing started.`, 'success');
      await new Promise((r) => setTimeout(r, 450));
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      if (err?.isAborted) {
        setUploadProgress(null);
        setFileError('Upload cancelled.');
        return;
      }
      const msg = err.message || 'Upload failed';
      setFileError(msg);
      addToast(msg, 'error');
    } finally {
      abortControllerRef.current = null;
      setIsUploading(false);
    }
  };

  const handlePreviewUrl = async () => {
    const trimmed = urlValue.trim();
    if (!trimmed) {
      setUrlError('Please enter a media URL.');
      return;
    }
    if (!isValidHttpUrl(trimmed)) {
      setUrlError('Please enter a valid http:// or https:// URL.');
      return;
    }

    await runUrlPreview(trimmed, episodeValue.trim());
  };

  const handleUrlSubmit = async () => {
    const trimmed = urlValue.trim();
    if (!trimmed) {
      setUrlError('Please enter a URL.');
      return;
    }
    if (!isValidHttpUrl(trimmed)) {
      setUrlError('Please enter a valid http:// or https:// URL.');
      return;
    }

    const episode = episodeValue.trim() || null;
    const oauthToken = youtubeOauthToken.trim() || null;
    const expectedKey = `${trimmed}||${episode || ''}`;
    previewRequestIdRef.current += 1;
    setIsPreviewing(false);
    setUrlError('');
    setIsUploading(true);
    try {
      let currentPreview = lastPreviewKeyRef.current === expectedKey ? previewData : null;
      if (!currentPreview) {
        try {
          const inspected = await previewMediaUrl(trimmed, episode);
          lastPreviewKeyRef.current = expectedKey;
          setPreviewData(inspected);
          currentPreview = inspected;
        } catch (_) {
          // If metadata preview times out or errors transiently, still allow queuing background ingest.
        }
      }

      if (
        currentPreview &&
        !currentPreview.supported &&
        currentPreview.availability !== 'temporarily_unavailable' &&
        !oauthToken &&
        !oauthStatus?.connected
      ) {
        if (currentPreview.reason) {
          setUrlError(currentPreview.reason);
        } else {
          setUrlError('This URL cannot be downloaded automatically from this server.');
        }
        return;
      }

      const result = await ingestMediaUrl(trimmed, episode, false, { youtubeOauthToken: oauthToken });
      if (result.deduplicated) {
        addToast('This URL is already imported or processing. Opening existing recording.', 'info');
      } else if (result.status === 'waiting_for_transcript') {
        addToast(
          result.error_message || 'Opened embedded YouTube workspace — import a transcript or upload video to unlock Ask AI.',
          'info'
        );
      } else if (result.processing_stage === 'fetching_transcript') {
        addToast('Fetching YouTube transcript in background.', 'info');
      } else if (oauthToken || oauthStatus?.connected || result.media_type === 'transcript') {
        addToast('YouTube captions retrieved. Processing and indexing transcript.', 'success');
      } else {
        addToast('URL import started. Downloading and transcribing in background.', 'success');
      }
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      const msg = err.message || 'URL import failed';
      setUrlError(msg);
      addToast(msg, 'error');
    } finally {
      setIsUploading(false);
    }
  };

  const handleOpenEmbeddedPlayer = async () => {
    const trimmed = urlValue.trim();
    if (!trimmed || !isValidHttpUrl(trimmed) || isUploading) return;
    setIsUploading(true);
    setUrlError('');
    try {
      const result = await ingestMediaUrl(trimmed, null, false, { embedOnly: true });
      addToast('Opened embedded YouTube player. Import a transcript or upload the video to enable Ask AI.', 'info');
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      const msg = err.message || 'Could not open embedded YouTube workspace.';
      setUrlError(msg);
      addToast(msg, 'error');
    } finally {
      setIsUploading(false);
    }
  };

  const handleTranscriptFileSelect = (file) => {
    if (!file) return;
    const ext = getFileExtension(file.name);
    if (!TRANSCRIPT_EXTENSIONS.includes(ext)) {
      setTranscriptError(`Unsupported transcript format '${ext || 'unknown'}'. Use .srt, .vtt, .txt, or .json.`);
      setTranscriptFile(null);
      return;
    }
    if (file.size === 0) {
      setTranscriptError('The selected transcript file is empty.');
      setTranscriptFile(null);
      return;
    }
    if (file.size > 10 * 1024 * 1024) {
      setTranscriptError('Transcript file exceeds the 10 MB limit.');
      setTranscriptFile(null);
      return;
    }
    setTranscriptError('');
    setTranscriptFile(file);
    if (!transcriptTitle.trim()) {
      setTranscriptTitle(file.name.replace(/\.[^.]+$/, ''));
    }
  };

  const handleTranscriptSubmit = async () => {
    if (isUploading) return;
    if (!transcriptFile && !transcriptText.trim()) {
      setTranscriptError('Paste transcript text or upload a .srt, .vtt, .txt, or .json transcript file.');
      return;
    }
    if (transcriptSourceUrl.trim() && !isValidHttpUrl(transcriptSourceUrl.trim())) {
      setTranscriptError('Please enter a valid http:// or https:// reference URL, or leave it blank.');
      return;
    }
    setTranscriptError('');
    setIsUploading(true);
    try {
      const result = await importTranscript({
        file: transcriptFile,
        transcriptText,
        title: transcriptTitle,
        sourceUrl: transcriptSourceUrl,
        recordingId: transcriptRecordingId,
      });
      addToast('Transcript import started. Indexing segments in background.', 'success');
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      const msg = err.message || 'Transcript import failed';
      setTranscriptError(msg);
      addToast(msg, 'error');
    } finally {
      setIsUploading(false);
    }
  };

  const switchToTranscriptWithUrlContext = () => {
    previewRequestIdRef.current += 1;
    setIsPreviewing(false);
    setTranscriptSourceUrl(urlValue.trim());
    if (previewData?.title) {
      setTranscriptTitle(previewData.title);
    }
    if (previewData?.thumbnail_url) {
      setTranscriptThumbnailUrl(previewData.thumbnail_url);
    }
    setTranscriptError('');
    setTab('transcript');
  };

  const quickHint = urlValue.trim() ? guessQuickHint(urlValue) : null;
  const isVideoFile =
    selectedFile &&
    (VIDEO_EXTENSIONS.includes(getFileExtension(selectedFile.name)) ||
      selectedFile.type?.startsWith('video'));
  const previewBlocked =
    previewData &&
    !previewData.supported &&
    previewData.availability !== 'temporarily_unavailable';
  const handleConnectGoogleOAuth = async () => {
    try {
      const data = await getYouTubeAuthorizeUrl('/settings');
      if (data?.authorize_url) {
        window.location.href = data.authorize_url;
      }
    } catch (err) {
      addToast(err.message || 'Google YouTube OAuth is not configured on the backend.', 'error');
    }
  };

  const isServerBlockedError = Boolean(
    previewData?.availability === 'server_blocked' ||
    (previewData?.platform === 'ted' && previewData?.playable && !previewData?.supported) ||
    (urlError && /restricts automated (access|server downloads)|blocked server access|confirm you're not a bot|ted talk.*restricted|licensing or host/i.test(urlError))
  );

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="upload-title"
      onClick={e => { if (e.target === e.currentTarget) handleClose(); }}
    >
      <div className="modal" style={{ maxWidth: 560 }}>
        <div className="modal-header">
          <h2 className="modal-title" id="upload-title">Add Recording</h2>
          <button
            className="btn btn-ghost btn-icon"
            onClick={handleClose}
            disabled={isUploading}
            aria-label="Close"
          >
            <X size={16} />
          </button>
        </div>

        {/* Tabs */}
        <div className="tabs upload-dialog-tabs">
          <button
            className={`tab-btn ${tab === 'file' ? 'active' : ''}`}
            aria-label="Upload File"
            onClick={() => switchTab('file')}
          >
            <Upload size={14} style={{ flexShrink: 0 }} />
            <span><span className="upload-tab-prefix">Upload </span>File</span>
          </button>
          <button
            className={`tab-btn ${tab === 'url' ? 'active' : ''}`}
            aria-label="Add a Link"
            onClick={() => switchTab('url')}
          >
            <Link2 size={14} style={{ flexShrink: 0 }} />
            <span><span className="upload-tab-prefix">Add a </span>Link</span>
          </button>
          <button
            className={`tab-btn ${tab === 'transcript' ? 'active' : ''}`}
            aria-label="Import Transcript"
            onClick={() => switchTab('transcript')}
          >
            <FileText size={14} style={{ flexShrink: 0 }} />
            <span><span className="upload-tab-prefix">Import </span>Transcript</span>
          </button>
        </div>

        <div className="modal-body">
          {tab === 'file' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <div
                className={`drop-zone ${isDragging ? 'dragging' : ''}`}
                onDragOver={e => { e.preventDefault(); setIsDragging(true); }}
                onDragLeave={() => setIsDragging(false)}
                onDrop={onDrop}
                onClick={() => fileInputRef.current?.click()}
                role="button"
                tabIndex={0}
                aria-label="Drop or click to select a file"
                onKeyDown={e => { if (e.key === 'Enter' || e.key === ' ') fileInputRef.current?.click(); }}
              >
                <div className="drop-zone-icon">
                  {selectedFile
                    ? (isVideoFile ? <FileVideo size={22} color="var(--color-accent-fg)" /> : <FileAudio size={22} color="var(--color-accent-fg)" />)
                    : <Upload size={22} />}
                </div>
                {selectedFile ? (
                  <>
                    <p style={{ fontWeight: 'var(--weight-medium)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
                      {selectedFile.name}
                    </p>
                    <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                      {(selectedFile.size / (1024 * 1024)).toFixed(1)} MB
                    </p>
                  </>
                ) : (
                  <>
                    <p style={{ fontWeight: 'var(--weight-medium)', fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)' }}>
                      Drop file here or click to browse
                    </p>
                    <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                      Supports MP4, MOV, MKV, WebM, AVI, M4V video, and MP3, WAV, M4A, OGG, FLAC, AAC audio — up to {maxSizeMb} MB / {maxDurationHoursLabel}
                    </p>
                  </>
                )}
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="video/*,audio/*,.mp4,.mov,.mkv,.webm,.avi,.m4v,.mp3,.wav,.m4a,.ogg,.flac,.aac"
                  style={{ display: 'none' }}
                  disabled={isUploading}
                  onChange={e => {
                    const chosen = e.target.files?.[0];
                    if (chosen) selectFile(chosen);
                    e.target.value = '';
                  }}
                />
              </div>

              {isUploading && uploadProgress && (
                <div
                  role="progressbar"
                  aria-valuenow={uploadProgress.percent}
                  aria-valuemin={0}
                  aria-valuemax={100}
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 'var(--space-2)',
                    padding: 'var(--space-3)',
                    borderRadius: 'var(--radius-md)',
                    background: 'var(--color-bg-elevated)',
                    border: '1px solid var(--color-border-subtle)',
                  }}
                >
                  <div className="upload-progress-row">
                    <span style={{ fontWeight: 'var(--weight-semibold)', color: uploadProgress.phase === 'upload_completed' ? 'var(--color-success)' : 'var(--color-text-primary)' }}>
                      {uploadProgress.phase === 'upload_completed'
                        ? 'Upload completed — starting audio extraction & transcription in background'
                        : uploadProgress.phase === 'finalizing'
                          ? 'Uploading (finalizing chunks…)'
                          : 'Uploading'}
                    </span>
                    <span style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', fontFamily: 'var(--font-mono)' }}>
                      {uploadProgress.percent}%
                    </span>
                  </div>
                  <div
                    style={{
                      width: '100%',
                      height: 6,
                      borderRadius: 999,
                      background: 'var(--color-border-subtle)',
                      overflow: 'hidden',
                    }}
                  >
                    <div
                      style={{
                        width: `${uploadProgress.percent}%`,
                        height: '100%',
                        background: uploadProgress.phase === 'upload_completed' ? 'var(--color-success)' : 'var(--color-accent)',
                        transition: 'width 150ms ease',
                      }}
                    />
                  </div>
                  <div className="upload-progress-meta">
                    <span>
                      {(uploadProgress.loaded / (1024 * 1024)).toFixed(1)} / {(uploadProgress.total / (1024 * 1024)).toFixed(1)} MB
                    </span>
                    <span>
                      {[
                        formatUploadSpeed(uploadProgress.bytesPerSecond),
                        formatEta(uploadProgress.etaSeconds),
                      ].filter(Boolean).join(' · ')}
                    </span>
                  </div>
                </div>
              )}

              {fileError && (
                <div className="alert alert-danger animate-fade-up">
                  <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div className="alert-body">
                    <p className="alert-message">{fileError}</p>
                  </div>
                </div>
              )}

              {selectedFile && (
                <div className="modal-actions-row">
                  {isUploading ? (
                    <button className="btn btn-secondary" onClick={handleCancelUpload} disabled={uploadProgress?.phase === 'upload_completed'}>
                      Cancel Upload
                    </button>
                  ) : (
                    <button className="btn btn-secondary" onClick={() => { setSelectedFile(null); setFileError(''); setUploadProgress(null); }}>
                      Clear
                    </button>
                  )}
                  <button className="btn btn-primary" onClick={handleFileSubmit} disabled={isUploading}>
                    {isUploading ? (
                      <>
                        <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />
                        {uploadProgress?.phase === 'upload_completed'
                          ? 'Upload completed'
                          : `Uploading (${uploadProgress?.percent ?? 0}%)…`}
                      </>
                    ) : (
                      <><Upload size={14} /> Upload</>
                    )}
                  </button>
                </div>
              )}
            </div>
          )}

          {tab === 'url' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              {/* URL Input + Preview action */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <label
                  htmlFor="url-import-input"
                  style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}
                >
                  Video, Audio, Stream, or Podcast RSS URL
                </label>
                <div className="url-input-group">
                  <input
                    id="url-import-input"
                    className="input"
                    type="url"
                    placeholder="https://youtube.com/watch?v=... or https://example.com/video.mp4"
                    value={urlValue}
                    onChange={e => {
                      previewRequestIdRef.current += 1;
                      lastPreviewKeyRef.current = '';
                      setIsPreviewing(false);
                      setUrlValue(e.target.value);
                      setUrlError('');
                      setPreviewData(null);
                    }}
                    onKeyDown={e => {
                      if (e.key === 'Enter') {
                        e.preventDefault();
                        handlePreviewUrl();
                      }
                    }}
                    disabled={isUploading}
                  />
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={handlePreviewUrl}
                    disabled={isUploading || isPreviewing || !urlValue.trim()}
                    title="Inspect source metadata before importing"
                  >
                    {isPreviewing
                      ? <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />
                      : <Globe size={14} />}
                    Preview
                  </button>
                </div>
              </div>

              {/* Optional episode filter for RSS */}
              {quickHint === 'rss' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
                  <label style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)' }}>
                    Podcast Episode Filter (optional)
                  </label>
                  <input
                    className="input"
                    type="text"
                    placeholder="Leave blank for latest episode, or enter episode title"
                    value={episodeValue}
                    onChange={e => {
                      previewRequestIdRef.current += 1;
                      lastPreviewKeyRef.current = '';
                      setIsPreviewing(false);
                      setPreviewData(null);
                      setUrlError('');
                      setEpisodeValue(e.target.value);
                    }}
                    disabled={isUploading}
                  />
                </div>
              )}

              {/* Metadata Preview Card */}
              {previewData && (
                <div
                  className="card card-sm animate-fade-up url-preview-card"
                  style={{
                    background: 'var(--color-bg-elevated)',
                    borderColor: previewData.supported ? 'var(--color-success-border)' : 'var(--color-warning-border)',
                  }}
                >
                  {previewData.thumbnail_url ? (
                    <img
                      src={previewData.thumbnail_url}
                      alt={previewData.title || 'Source thumbnail'}
                      style={{
                        width: 96,
                        height: 56,
                        objectFit: 'cover',
                        borderRadius: 'var(--radius-md)',
                        flexShrink: 0,
                        background: 'var(--color-bg-overlay)',
                      }}
                    />
                  ) : (
                    <div
                      style={{
                        width: 56,
                        height: 56,
                        borderRadius: 'var(--radius-md)',
                        background: 'var(--color-bg-overlay)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        flexShrink: 0,
                        color: 'var(--color-text-muted)',
                      }}
                    >
                      {previewData.media_type === 'video' ? <FileVideo size={22} /> : <FileAudio size={22} />}
                    </div>
                  )}

                  <div style={{ flex: 1, minWidth: 0 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 3, flexWrap: 'wrap' }}>
                      <span className="badge badge-default" style={{ textTransform: 'uppercase', fontSize: 10 }}>
                        {previewData.platform}
                      </span>
                      {previewData.supported ? (
                        <span className="badge badge-ready" style={{ fontSize: 10 }}>
                          <CheckCircle2 size={10} /> {previewData.provider === 'supadata' ? 'Transcript Ready' : 'Supported'}
                        </span>
                      ) : (previewData.availability === 'server_blocked' || previewData.playable) && (previewData.platform === 'youtube' || previewData.platform === 'ted') ? (
                        <span className="badge badge-processing" style={{ fontSize: 10 }}>
                          <FileText size={10} /> Embed + Transcript Mode
                        </span>
                      ) : (
                        <span className="badge badge-failed" style={{ fontSize: 10 }}>
                          <ShieldAlert size={10} /> {previewData.availability.replace('_', ' ')}
                        </span>
                      )}
                      {previewData.duration_seconds && (
                        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                          <Clock size={11} /> {formatDuration(previewData.duration_seconds)}
                        </span>
                      )}
                    </div>
                    <p className="truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                      {previewData.title || previewData.url}
                    </p>
                    {previewData.uploader && (
                      <p className="truncate" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                        By {previewData.uploader}
                      </p>
                    )}
                  </div>
                </div>
              )}

              {/* Error / YouTube fallback notice with alternative actions */}
              {urlError && (
                <div
                  className={`alert ${isServerBlockedError && (quickHint === 'youtube' || previewData?.platform === 'youtube') ? 'alert-warning' : 'alert-danger'} animate-fade-up`}
                  style={{ flexDirection: 'column', gap: 'var(--space-2)' }}
                >
                  <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--space-2)', width: '100%' }}>
                    <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                    <div className="alert-body" style={{ flex: 1 }}>
                      <p className="alert-message">{urlError}</p>
                    </div>
                    {!isServerBlockedError && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        onClick={handlePreviewUrl}
                        disabled={isPreviewing || isUploading}
                        title="Retry inspection"
                      >
                        <RefreshCw size={12} />
                      </button>
                    )}
                  </div>
                  {isServerBlockedError && (
                    <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', paddingLeft: 23 }}>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={switchToTranscriptWithUrlContext}
                      >
                        <FileText size={12} /> Import Transcript Instead
                      </button>
                      {(quickHint === 'youtube' || previewData?.platform === 'youtube' || previewData?.platform === 'ted') && (
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={handleOpenEmbeddedPlayer}
                          disabled={isUploading}
                        >
                          <Play size={12} /> Open Embedded Player
                        </button>
                      )}
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => setTab('file')}
                      >
                        <Upload size={12} /> Upload Video File
                      </button>
                    </div>
                  )}
                </div>
              )}

              {(quickHint === 'youtube' || previewData?.platform === 'youtube') && (
                <details
                  open={Boolean(oauthStatus?.connected)}
                  style={{
                    padding: 'var(--space-2) var(--space-3)',
                    borderRadius: 'var(--radius-md)',
                    background: 'var(--color-bg-elevated)',
                    border: '1px solid var(--color-border-subtle)',
                    fontSize: 'var(--text-xs)',
                    color: 'var(--color-text-secondary)',
                  }}
                >
                  <summary style={{ cursor: 'pointer', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                    Creator Option: Official YouTube Captions API (Videos You Manage)
                  </summary>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', marginTop: 'var(--space-2)' }}>
                    <p style={{ lineHeight: 'var(--leading-relaxed)' }}>
                      Official Google Captions API retrieves captions only for YouTube videos you own or manage. Third-party videos require <strong>Import Transcript Instead</strong> (.srt, .vtt, or pasted text) or direct video upload.
                    </p>
                    {oauthStatus?.connected ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                        <span className="badge badge-ready" style={{ fontSize: 10 }}>
                          Google Connected{oauthStatus.channel_title ? ` (${oauthStatus.channel_title})` : ''}
                        </span>
                        <span style={{ color: 'var(--color-text-muted)' }}>Click Import above to check &amp; pull captions for videos you manage.</span>
                      </div>
                    ) : oauthStatus?.oauth_configured ? (
                      <div>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={handleConnectGoogleOAuth}
                        >
                          Connect Google Account (Captions Permission)
                        </button>
                      </div>
                    ) : (
                      <p style={{ color: 'var(--color-text-muted)' }}>
                        Google OAuth credentials are managed strictly on the backend and are optional.
                      </p>
                    )}
                    <input
                      className="input"
                      type="password"
                      autoComplete="off"
                      placeholder="Optional manual OAuth 2.0 Bearer token (never saved)"
                      value={youtubeOauthToken}
                      onChange={e => setYoutubeOauthToken(e.target.value)}
                      disabled={isUploading}
                    />
                  </div>
                </details>
              )}

              {/* Supported Sources Guide */}
              <div
                style={{
                  padding: 'var(--space-3) var(--space-4)',
                  borderRadius: 'var(--radius-lg)',
                  background: 'var(--color-bg-elevated)',
                  border: '1px solid var(--color-border-subtle)',
                  display: 'flex',
                  gap: 'var(--space-3)',
                  alignItems: 'flex-start',
                }}
              >
                <Info size={14} color="var(--color-text-muted)" style={{ flexShrink: 0, marginTop: 2 }} />
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                  <p style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)', marginBottom: 2 }}>
                    Supported URL Sources (up to {maxUrlSizeMb} MB / {maxDurationHoursLabel})
                  </p>
                  <p>
                    Direct MP4, WebM, MP3, WAV, M4A, OGG, and FLAC URLs, plus Vimeo, public HLS/DASH streams, and Podcast RSS feeds import directly. YouTube &amp; TED support embedded playback alongside authorized transcripts (.srt, .vtt, pasted text, or Google OAuth captions for videos you manage) or direct media file upload.
                  </p>
                </div>
              </div>

              <div className="modal-actions-row">
                <button className="btn btn-secondary" onClick={handleClose} disabled={isUploading}>
                  Cancel
                </button>
                <button
                  className="btn btn-primary"
                  onClick={handleUrlSubmit}
                  disabled={
                    isUploading ||
                    isPreviewing ||
                    !urlValue.trim() ||
                    (Boolean(previewBlocked) && !youtubeOauthToken.trim() && !oauthStatus?.connected)
                  }
                  title={
                    previewBlocked && !youtubeOauthToken.trim() && !oauthStatus?.connected
                      ? 'Use Open Embedded Player, Import Transcript Instead, Upload Video File, or connect Google OAuth for videos you manage.'
                      : undefined
                  }
                >
                  {isUploading
                    ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Importing…</>
                    : <><Link2 size={14} /> Import</>}
                </button>
              </div>
            </div>
          )}

          {tab === 'transcript' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
              {(transcriptThumbnailUrl || transcriptRecordingId) && (
                <div
                  className="card card-sm url-preview-card"
                  style={{
                    background: 'var(--color-bg-elevated)',
                    borderColor: 'var(--color-border-subtle)',
                  }}
                >
                  {transcriptThumbnailUrl && (
                    <img
                      src={transcriptThumbnailUrl}
                      alt={transcriptTitle || 'Video thumbnail'}
                      style={{
                        width: 84,
                        height: 48,
                        objectFit: 'cover',
                        borderRadius: 'var(--radius-md)',
                        flexShrink: 0,
                        background: 'var(--color-bg-overlay)',
                      }}
                    />
                  )}
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <span className="badge badge-default" style={{ fontSize: 10, marginBottom: 3 }}>
                      {transcriptRecordingId ? 'Attaching to existing recording' : 'Linked YouTube source'}
                    </span>
                    <p className="truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                      {transcriptTitle || transcriptSourceUrl || 'Transcript Import'}
                    </p>
                  </div>
                </div>
              )}

              <div className="transcript-meta-grid">
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <label htmlFor="transcript-title-input" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)' }}>
                    Recording Title (optional)
                  </label>
                  <input
                    id="transcript-title-input"
                    className="input"
                    type="text"
                    placeholder="Auto-filled from YouTube link or filename"
                    value={transcriptTitle}
                    onChange={e => setTranscriptTitle(e.target.value)}
                    disabled={isUploading}
                  />
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <label htmlFor="transcript-source-url-input" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)' }}>
                    YouTube / Source URL (optional)
                  </label>
                  <input
                    id="transcript-source-url-input"
                    className="input"
                    type="url"
                    placeholder="https://youtube.com/watch?v=..."
                    value={transcriptSourceUrl}
                    onChange={e => setTranscriptSourceUrl(e.target.value)}
                    disabled={isUploading}
                  />
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                  <label htmlFor="transcript-text-area" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-secondary)' }}>
                    Paste Transcript (YouTube &ldquo;Show transcript&rdquo;, SRT, VTT, or plain text)
                  </label>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => transcriptFileInputRef.current?.click()}
                    disabled={isUploading}
                  >
                    <Upload size={12} /> {transcriptFile ? transcriptFile.name : 'Choose .srt/.vtt/.txt'}
                  </button>
                  <input
                    ref={transcriptFileInputRef}
                    type="file"
                    accept=".srt,.vtt,.txt,.json,text/plain,text/vtt,application/json"
                    style={{ display: 'none' }}
                    disabled={isUploading}
                    onChange={e => {
                      const chosen = e.target.files?.[0];
                      if (chosen) handleTranscriptFileSelect(chosen);
                      e.target.value = '';
                    }}
                  />
                </div>
                <textarea
                  id="transcript-text-area"
                  className="input"
                  rows={6}
                  placeholder={"0:00\nWelcome back to the channel.\n0:15\nHere is what we are covering today..."}
                  value={transcriptText}
                  onChange={e => {
                    setTranscriptText(e.target.value);
                    setTranscriptError('');
                  }}
                  disabled={isUploading || Boolean(transcriptFile)}
                  style={{ resize: 'vertical', minHeight: 120, fontFamily: 'inherit', lineHeight: 1.45 }}
                />
                {transcriptFile && (
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                    <span>Selected file: <strong>{transcriptFile.name}</strong></span>
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setTranscriptFile(null)} disabled={isUploading}>
                      Clear file
                    </button>
                  </div>
                )}
              </div>

              {transcriptError && (
                <div className="alert alert-danger animate-fade-up">
                  <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div className="alert-body">
                    <p className="alert-message">{transcriptError}</p>
                  </div>
                </div>
              )}

              <div
                style={{
                  padding: 'var(--space-3) var(--space-4)',
                  borderRadius: 'var(--radius-lg)',
                  background: 'var(--color-bg-elevated)',
                  border: '1px solid var(--color-border-subtle)',
                  display: 'flex',
                  gap: 'var(--space-3)',
                  alignItems: 'flex-start',
                }}
              >
                <Info size={14} color="var(--color-text-muted)" style={{ flexShrink: 0, marginTop: 2 }} />
                <div style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                  <p style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)', marginBottom: 2 }}>
                    Reliable YouTube &amp; Long-Video Alternative (up to {maxDurationHoursLabel})
                  </p>
                  <p>
                    Open the video on YouTube, click <strong>&hellip;more &rarr; Show transcript</strong>, and paste it here (or upload an <code>.srt</code> or <code>.vtt</code> file). EchoTrace preserves timestamps, saves searchable sections, enables Ask AI, and pairs playback with the embedded YouTube player.
                  </p>
                </div>
              </div>

              <div className="modal-actions-row">
                <button className="btn btn-secondary" onClick={handleClose} disabled={isUploading}>
                  Cancel
                </button>
                <button
                  className="btn btn-primary"
                  onClick={handleTranscriptSubmit}
                  disabled={isUploading || (!transcriptFile && !transcriptText.trim())}
                >
                  {isUploading
                    ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Indexing…</>
                    : <><FileText size={14} /> Import Transcript</>}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
