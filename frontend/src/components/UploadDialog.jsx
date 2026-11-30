import React, { useState, useRef } from 'react';
import { Upload, Link2, X, Loader2, AlertTriangle, FileAudio, FileVideo, Rss } from 'lucide-react';
import { uploadMediaFile, ingestMediaUrl } from '../api';
import { useToast } from '../contexts/ToastContext';

// Exact formats supported by backend ingestion pipeline and FFmpeg demuxer
const ALLOWED_EXTENSIONS = ['.mp4', '.mp3', '.wav', '.m4a'];
const MAX_SIZE_MB = 100;
const MAX_SIZE_BYTES = MAX_SIZE_MB * 1024 * 1024;

function isYouTubeOrTED(urlStr) {
  try {
    const url = new URL(urlStr);
    const h = url.hostname.replace(/^www\./, '').toLowerCase();
    return h === 'youtube.com' || h.endsWith('.youtube.com') || h === 'youtu.be' || h === 'ted.com' || h.endsWith('.ted.com');
  } catch {
    return false;
  }
}

function guessUrlType(urlStr) {
  try {
    const url = new URL(urlStr);
    const h = url.hostname.replace(/^www\./, '').toLowerCase();
    if (h === 'youtube.com' || h.endsWith('.youtube.com') || h === 'youtu.be' || h === 'ted.com') return 'blocked';
    const path = url.pathname.toLowerCase();
    if (path.endsWith('.xml') || path.endsWith('/feed') || path.includes('rss') || path.includes('feed')) return 'rss';
    return 'direct';
  } catch {
    return 'direct';
  }
}

function getFileExtension(filename) {
  if (!filename || typeof filename !== 'string') return '';
  const idx = filename.lastIndexOf('.');
  return idx !== -1 ? filename.slice(idx).toLowerCase() : '';
}

export default function UploadDialog({ open, onClose, onUploadSuccess }) {
  const [tab, setTab] = useState('file');
  const [isDragging, setIsDragging] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [fileError, setFileError] = useState('');
  const [urlValue, setUrlValue] = useState('');
  const [episodeValue, setEpisodeValue] = useState('');
  const [urlError, setUrlError] = useState('');
  const [isUploading, setIsUploading] = useState(false);
  const fileInputRef = useRef(null);
  const { addToast } = useToast();

  if (!open) return null;

  const reset = () => {
    setSelectedFile(null);
    setFileError('');
    setUrlValue('');
    setEpisodeValue('');
    setUrlError('');
    setIsUploading(false);
    setTab('file');
  };

  const handleClose = () => {
    if (isUploading) return;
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
      return `File size (${sizeMb} MB) exceeds the ${MAX_SIZE_MB} MB limit. Please upload a file under ${MAX_SIZE_MB} MB.`;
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

  const handleUrlSubmit = async () => {
    const trimmed = urlValue.trim();
    if (!trimmed) { setUrlError('Please enter a URL.'); return; }
    if (isYouTubeOrTED(trimmed)) {
      setUrlError('Direct YouTube and TED downloading is restricted. Please provide a direct MP4, MP3, WAV, M4A file URL or podcast RSS feed.');
      return;
    }
    setUrlError('');
    setIsUploading(true);
    try {
      const episode = episodeValue.trim() || null;
      const result = await ingestMediaUrl(trimmed, episode);
      addToast('URL ingestion started.', 'success');
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      const msg = err.message || 'Ingestion failed';
      setUrlError(msg);
      addToast(msg, 'error');
    } finally {
      setIsUploading(false);
    }
  };

  const urlType = urlValue.trim() ? guessUrlType(urlValue.trim()) : null;
  const isVideoFile = selectedFile && (getFileExtension(selectedFile.name) === '.mp4' || selectedFile.type?.startsWith('video'));

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="upload-title"
      onClick={e => { if (e.target === e.currentTarget) handleClose(); }}
    >
      <div className="modal">
        <div className="modal-header">
          <h2 className="modal-title" id="upload-title">Add Recording</h2>
          <button className="btn btn-ghost btn-icon" onClick={handleClose} disabled={isUploading} aria-label="Close">
            <X size={16} />
          </button>
        </div>

        {/* Tabs */}
        <div className="tabs" style={{ padding: '0 var(--space-6)' }}>
          <button className={`tab-btn ${tab === 'file' ? 'active' : ''}`} onClick={() => !isUploading && setTab('file')}>
            <Upload size={14} />
            Upload File
          </button>
          <button className={`tab-btn ${tab === 'url' ? 'active' : ''}`} onClick={() => !isUploading && setTab('url')}>
            <Link2 size={14} />
            From URL / RSS
          </button>
        </div>

        <div className="modal-body">
          {tab === 'file' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              {/* Drop Zone */}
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
                    {isUploading ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Uploading…</> : <><Upload size={14} /> Upload Video</>}
                  </button>
                </div>
              )}
            </div>
          )}

          {tab === 'url' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <label style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                  Media URL or Podcast RSS Feed
                </label>
                <input
                  className="input"
                  type="url"
                  placeholder="https://example.com/recording.mp4 or podcast RSS"
                  value={urlValue}
                  onChange={e => { setUrlValue(e.target.value); setUrlError(''); }}
                  disabled={isUploading}
                />
                {urlType === 'rss' && (
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-info)' }}>
                    Detected as an RSS feed. We'll download the latest episode by default.
                  </p>
                )}
                {urlType === 'blocked' && (
                  <div className="alert alert-warning animate-fade-up">
                    <AlertTriangle size={14} style={{ flexShrink: 0 }} />
                    <div className="alert-body">
                      <p className="alert-title">YouTube & TED not supported</p>
                      <p className="alert-message">Direct downloads are restricted by platform policy. Please use a direct MP4, MP3, WAV, M4A URL or podcast RSS feed.</p>
                    </div>
                  </div>
                )}
              </div>

              {urlType === 'rss' && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                  <label style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                    Episode (optional)
                  </label>
                  <input
                    className="input"
                    type="text"
                    placeholder="Episode title or leave blank for latest"
                    value={episodeValue}
                    onChange={e => setEpisodeValue(e.target.value)}
                    disabled={isUploading}
                  />
                </div>
              )}

              {urlError && (
                <div className="alert alert-danger animate-fade-up">
                  <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                  <div className="alert-body">
                    <p className="alert-message">{urlError}</p>
                  </div>
                </div>
              )}

              <div style={{ display: 'flex', justifyContent: 'flex-end' }}>
                <button
                  className="btn btn-primary"
                  onClick={handleUrlSubmit}
                  disabled={isUploading || !urlValue.trim() || urlType === 'blocked'}
                >
                  {isUploading
                    ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Processing…</>
                    : <><Rss size={14} /> Ingest</>}
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
