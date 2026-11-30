import React, { useState, useRef, useCallback } from 'react';
import { Upload, Link2, X, Loader2, AlertTriangle, FileAudio, FileVideo, Rss } from 'lucide-react';
import { uploadMediaFile, ingestMediaUrl } from '../api';
import { useToast } from '../contexts/ToastContext';

const ACCEPTED_TYPES = [
  'audio/mpeg', 'audio/mp4', 'audio/wav', 'audio/ogg', 'audio/flac', 'audio/webm',
  'video/mp4', 'video/webm', 'video/quicktime', 'video/x-msvideo', 'video/x-matroska',
];
const MAX_SIZE_MB = 500;

function isYouTubeOrTED(urlStr) {
  try {
    const url = new URL(urlStr);
    const h = url.hostname.replace(/^www\./, '');
    return h === 'youtube.com' || h === 'youtu.be' || h === 'ted.com';
  } catch {
    return false;
  }
}

function guessUrlType(urlStr) {
  try {
    const url = new URL(urlStr);
    const h = url.hostname.replace(/^www\./, '');
    if (h === 'youtube.com' || h === 'youtu.be' || h === 'ted.com') return 'blocked';
    const path = url.pathname.toLowerCase();
    if (path.endsWith('.xml') || path.endsWith('/feed') || path.includes('rss') || path.includes('feed')) return 'rss';
    return 'direct';
  } catch {
    return 'direct';
  }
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
    if (!ACCEPTED_TYPES.includes(file.type)) {
      return `Unsupported format: ${file.type || 'unknown'}. Please upload an audio or video file.`;
    }
    if (file.size > MAX_SIZE_MB * 1024 * 1024) {
      return `File is too large (max ${MAX_SIZE_MB} MB).`;
    }
    return null;
  };

  const selectFile = (file) => {
    const err = validateFile(file);
    if (err) { setFileError(err); setSelectedFile(null); return; }
    setFileError('');
    setSelectedFile(file);
  };

  const onDrop = (e) => {
    e.preventDefault();
    setIsDragging(false);
    const file = e.dataTransfer.files[0];
    if (file) selectFile(file);
  };

  const handleFileSubmit = async () => {
    if (!selectedFile) return;
    setIsUploading(true);
    try {
      const result = await uploadMediaFile(selectedFile);
      addToast(`Upload started: ${selectedFile.name}`, 'success');
      reset();
      onClose();
      onUploadSuccess(result.recording_id);
    } catch (err) {
      setFileError(err.message || 'Upload failed');
      addToast('Upload failed. Please try again.', 'error');
    } finally {
      setIsUploading(false);
    }
  };

  const handleUrlSubmit = async () => {
    const trimmed = urlValue.trim();
    if (!trimmed) { setUrlError('Please enter a URL.'); return; }
    if (isYouTubeOrTED(trimmed)) {
      setUrlError('YouTube and TED URLs are not supported due to their terms of service. Please use direct audio/video file URLs or podcast RSS feeds.');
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
      setUrlError(err.message || 'Ingestion failed');
      addToast('URL ingestion failed. Please try again.', 'error');
    } finally {
      setIsUploading(false);
    }
  };

  const urlType = urlValue.trim() ? guessUrlType(urlValue.trim()) : null;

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
                    ? (selectedFile.type.startsWith('video') ? <FileVideo size={22} /> : <FileAudio size={22} />)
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
                      Supports MP3, MP4, WAV, OGG, FLAC, WebM, MOV — up to {MAX_SIZE_MB} MB
                    </p>
                  </>
                )}
                <input
                  ref={fileInputRef}
                  type="file"
                  accept={ACCEPTED_TYPES.join(',')}
                  style={{ display: 'none' }}
                  onChange={e => { if (e.target.files[0]) selectFile(e.target.files[0]); }}
                />
              </div>

              {fileError && (
                <div className="alert alert-danger">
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
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <label style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                  Media URL or Podcast RSS Feed
                </label>
                <input
                  className="input"
                  type="url"
                  placeholder="https://example.com/episode.mp3"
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
                  <div className="alert alert-warning">
                    <AlertTriangle size={14} style={{ flexShrink: 0 }} />
                    <div className="alert-body">
                      <p className="alert-title">YouTube & TED not supported</p>
                      <p className="alert-message">These platforms prohibit automated downloads. Use a direct audio/video URL or podcast RSS feed instead.</p>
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
                <div className="alert alert-danger">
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
