import React, { useState, useRef, useEffect } from 'react';
import {
  Upload,
  Link2,
  X,
  Loader2,
  AlertTriangle,
  FileAudio,
  FileVideo,
  Globe,
  CheckCircle2,
  ShieldAlert,
  Clock,
  RefreshCw,
  Info,
} from 'lucide-react';
import { uploadMediaFile, ingestMediaUrl, previewMediaUrl } from '../api';
import { useToast } from '../contexts/ToastContext';

// Exact formats supported by backend local upload endpoint
const ALLOWED_EXTENSIONS = ['.mp4', '.mp3', '.wav', '.m4a'];
const MAX_SIZE_MB = 100;
const MAX_SIZE_BYTES = MAX_SIZE_MB * 1024 * 1024;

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

export default function UploadDialog({ open, initialTab = 'file', onClose, onUploadSuccess }) {
  const [tab, setTab] = useState(initialTab === 'url' ? 'url' : 'file');
  const [isDragging, setIsDragging] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [fileError, setFileError] = useState('');

  // URL import state
  const [urlValue, setUrlValue] = useState('');
  const [episodeValue, setEpisodeValue] = useState('');
  const [urlError, setUrlError] = useState('');
  const [isPreviewing, setIsPreviewing] = useState(false);
  const [previewData, setPreviewData] = useState(null);
  const [isUploading, setIsUploading] = useState(false);

  const fileInputRef = useRef(null);
  const { addToast } = useToast();

  useEffect(() => {
    if (open) {
      setTab(initialTab === 'url' ? 'url' : 'file');
    }
  }, [open, initialTab]);

  if (!open) return null;

  const reset = () => {
    setSelectedFile(null);
    setFileError('');
    setUrlValue('');
    setEpisodeValue('');
    setUrlError('');
    setPreviewData(null);
    setIsPreviewing(false);
    setIsUploading(false);
    setTab(initialTab === 'url' ? 'url' : 'file');
  };

  const handleClose = () => {
    if (isUploading || isPreviewing) return;
    reset();
    onClose();
  };

  const validateFile = (file) => {
    if (!file) return 'Please select a file to upload.';
    const ext = getFileExtension(file.name);

    if (!ext || !ALLOWED_EXTENSIONS.includes(ext)) {
      return `Unsupported format '${ext || 'unknown'}'. EchoTrace supports MP4 video, and MP3, WAV, M4A audio.`;
    }
    if (file.size > MAX_SIZE_BYTES) {
      const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
      return `File size (${sizeMb} MB) exceeds the ${MAX_SIZE_MB} MB limit.`;
    }
    if (file.size === 0) {
      return 'The selected file is empty (0 bytes).';
    }
    return null;
  };

  const selectFile = (file) => {
    const err = validateFile(file);
    if (err) {
      setFileError(err);
      setSelectedFile(null);
      return;
    }
    setFileError('');
    setSelectedFile(file);
  };

  const onDrop = (e) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files?.[0];
    if (file) selectFile(file);
  };

  const handleFileSubmit = async () => {
    if (!selectedFile) return;
    setIsUploading(true);
    setFileError('');
    try {
      const result = await uploadMediaFile(selectedFile);
      addToast(`Upload started: ${selectedFile.name}`, 'success');
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      const msg = err.message || 'Upload failed';
      setFileError(msg);
      addToast(msg, 'error');
    } finally {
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

    setUrlError('');
    setPreviewData(null);
    setIsPreviewing(true);
    try {
      const data = await previewMediaUrl(trimmed, episodeValue.trim() || null);
      setPreviewData(data);
      if (!data.supported && data.reason) {
        setUrlError(data.reason);
      }
    } catch (err) {
      setUrlError(err.message || 'Could not inspect URL.');
    } finally {
      setIsPreviewing(false);
    }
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

    setUrlError('');
    setIsUploading(true);
    try {
      const episode = episodeValue.trim() || null;
      const result = await ingestMediaUrl(trimmed, episode);
      if (result.deduplicated) {
        addToast('This URL is already imported or processing. Opening existing recording.', 'info');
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

  const quickHint = urlValue.trim() ? guessQuickHint(urlValue) : null;
  const isVideoFile = selectedFile && (getFileExtension(selectedFile.name) === '.mp4' || selectedFile.type?.startsWith('video'));
  const previewBlocked = previewData && !previewData.supported;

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
            disabled={isUploading || isPreviewing}
            aria-label="Close"
          >
            <X size={16} />
          </button>
        </div>

        {/* Tabs */}
        <div className="tabs" style={{ padding: '0 var(--space-6)' }}>
          <button
            className={`tab-btn ${tab === 'file' ? 'active' : ''}`}
            onClick={() => !isUploading && !isPreviewing && setTab('file')}
          >
            <Upload size={14} />
            Upload File
          </button>
          <button
            className={`tab-btn ${tab === 'url' ? 'active' : ''}`}
            onClick={() => !isUploading && !isPreviewing && setTab('url')}
          >
            <Link2 size={14} />
            Add a Link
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
                      Supports MP4 video, and MP3, WAV, M4A audio — up to {MAX_SIZE_MB} MB
                    </p>
                  </>
                )}
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".mp4,.mp3,.wav,.m4a,video/mp4,audio/mpeg,audio/wav,audio/mp4,audio/x-m4a"
                  style={{ display: 'none' }}
                  onChange={e => { if (e.target.files?.[0]) selectFile(e.target.files[0]); }}
                />
              </div>

              {fileError && (
                <div className="alert alert-danger animate-fade-up">
                  <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div className="alert-body">
                    <p className="alert-message">{fileError}</p>
                  </div>
                </div>
              )}

              {selectedFile && (
                <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 'var(--space-2)' }}>
                  <button className="btn btn-secondary" onClick={() => { setSelectedFile(null); setFileError(''); }} disabled={isUploading}>
                    Clear
                  </button>
                  <button className="btn btn-primary" onClick={handleFileSubmit} disabled={isUploading}>
                    {isUploading ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Uploading…</> : <><Upload size={14} /> Upload</>}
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
                <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
                  <input
                    id="url-import-input"
                    className="input"
                    type="url"
                    placeholder="https://youtube.com/watch?v=... or https://example.com/video.mp4"
                    value={urlValue}
                    onChange={e => {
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
                    disabled={isUploading || isPreviewing}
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
                    onChange={e => setEpisodeValue(e.target.value)}
                    disabled={isUploading || isPreviewing}
                  />
                </div>
              )}

              {/* Metadata Preview Card */}
              {previewData && (
                <div
                  className="card card-sm animate-fade-up"
                  style={{
                    background: 'var(--color-bg-elevated)',
                    borderColor: previewData.supported ? 'var(--color-success-border)' : 'var(--color-warning-border)',
                    display: 'flex',
                    gap: 'var(--space-3)',
                    alignItems: 'center',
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
                          <CheckCircle2 size={10} /> Supported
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
                  </div>
                </div>
              )}

              {/* Error banner with retry when applicable */}
              {urlError && (
                <div className="alert alert-danger animate-fade-up">
                  <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div className="alert-body">
                    <p className="alert-message">{urlError}</p>
                  </div>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={handlePreviewUrl}
                    disabled={isPreviewing || isUploading}
                    title="Retry inspection"
                  >
                    <RefreshCw size={12} />
                  </button>
                </div>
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
                    Supported URL Sources (up to {MAX_SIZE_MB} MB / 2 hrs)
                  </p>
                  <p>
                    Publicly accessible video links (YouTube, Vimeo, and compatible sites where downloading is permitted), direct MP4/WebM/MP3/WAV/M4A/OGG/FLAC URLs, public HLS/DASH streams, and Podcast RSS feeds. Private, login-gated, paywalled, DRM-protected, and live streams are not supported.
                  </p>
                </div>
              </div>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 'var(--space-2)' }}>
                <button className="btn btn-secondary" onClick={handleClose} disabled={isUploading || isPreviewing}>
                  Cancel
                </button>
                <button
                  className="btn btn-primary"
                  onClick={handleUrlSubmit}
                  disabled={isUploading || isPreviewing || !urlValue.trim() || Boolean(previewBlocked)}
                >
                  {isUploading
                    ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Importing…</>
                    : <><Link2 size={14} /> Import</>}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
