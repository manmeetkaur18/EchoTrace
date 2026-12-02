import React, { useRef, useState, useEffect, forwardRef, useImperativeHandle } from 'react';
import { Play, Pause, Volume2, VolumeX, Mic, Film, Maximize2 } from 'lucide-react';
import { getMediaStreamUrl } from '../api';

function formatTime(seconds) {
  if (!seconds || isNaN(seconds) || seconds < 0) return '0:00';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2,'0')}:${String(s).padStart(2,'0')}`;
  return `${m}:${String(s).padStart(2,'0')}`;
}

const MediaPlayer = forwardRef(function MediaPlayer({ recording, onTimeUpdate, targetSeekTime }, ref) {
  const mediaRef = useRef(null);
  const progressBarRef = useRef(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isMuted, setIsMuted] = useState(false);
  const [volume, setVolume] = useState(1);

  const isVideo = recording?.media_type === 'video';
  const streamUrl = recording ? getMediaStreamUrl(recording.recording_id) : null;

  useImperativeHandle(ref, () => ({
    seekTo: (seconds) => {
      if (mediaRef.current) {
        mediaRef.current.currentTime = Math.max(0, seconds);
        mediaRef.current.play().catch(() => {});
      }
    },
  }));

  // Apply external seek
  useEffect(() => {
    if (targetSeekTime != null && mediaRef.current) {
      mediaRef.current.currentTime = Math.max(0, targetSeekTime);
      mediaRef.current.play().catch(() => {});
    }
  }, [targetSeekTime]);

  // Reset on recording change
  useEffect(() => {
    setIsPlaying(false);
    setCurrentTime(0);
    setDuration(0);
    if (mediaRef.current) {
      mediaRef.current.pause();
    }
  }, [recording?.recording_id]);

  const handleTimeUpdate = () => {
    const t = mediaRef.current?.currentTime || 0;
    setCurrentTime(t);
    onTimeUpdate?.(t);
  };

  const handleLoadedMetadata = () => {
    setDuration(mediaRef.current?.duration || 0);
    if (targetSeekTime != null && mediaRef.current) {
      mediaRef.current.currentTime = Math.max(0, targetSeekTime);
      mediaRef.current.play().catch(() => {});
    }
  };

  const togglePlay = () => {
    if (!mediaRef.current) return;
    if (isPlaying) {
      mediaRef.current.pause();
    } else {
      mediaRef.current.play().catch(() => {});
    }
  };

  const toggleMute = () => {
    if (!mediaRef.current) return;
    mediaRef.current.muted = !isMuted;
    setIsMuted(!isMuted);
  };

  const handleProgressClick = (e) => {
    if (!progressBarRef.current || !mediaRef.current || !duration) return;
    const rect = progressBarRef.current.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    mediaRef.current.currentTime = pct * duration;
  };

  const handleVolumeChange = (e) => {
    const v = parseFloat(e.target.value);
    setVolume(v);
    if (mediaRef.current) {
      mediaRef.current.volume = v;
      setIsMuted(v === 0);
    }
  };

  const handleFullscreen = () => {
    if (mediaRef.current) {
      if (mediaRef.current.requestFullscreen) mediaRef.current.requestFullscreen();
    }
  };

  const progress = duration > 0 ? (currentTime / duration) * 100 : 0;

  if (!recording || recording.status !== 'ready') {
    return (
      <div className="media-player" style={{ padding: 'var(--space-8)', display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', gap: 'var(--space-3)', minHeight: 160 }}>
        {!recording
          ? <><Mic size={28} color="var(--color-text-disabled)" /><p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>Select a recording to begin</p></>
          : recording.status === 'processing'
            ? <><div className="spinner spinner-lg" /><p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>Processing recording…</p></>
            : recording.status === 'failed'
              ? <><Film size={28} color="var(--color-danger)" /><p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-danger)' }}>Processing failed</p></>
              : <><div className="spinner spinner-lg" /><p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>Preparing…</p></>}
      </div>
    );
  }

  return (
    <div className="media-player">
      {/* Video display */}
      {isVideo && (
        <div className="player-video-wrap">
          <video
            ref={mediaRef}
            src={streamUrl}
            onTimeUpdate={handleTimeUpdate}
            onLoadedMetadata={handleLoadedMetadata}
            onPlay={() => setIsPlaying(true)}
            onPause={() => setIsPlaying(false)}
            onEnded={() => setIsPlaying(false)}
            preload="metadata"
            style={{ width: '100%', height: '100%', objectFit: 'contain' }}
          />
        </div>
      )}

      {/* Audio element (hidden) */}
      {!isVideo && (
        <audio
          ref={mediaRef}
          src={streamUrl}
          onTimeUpdate={handleTimeUpdate}
          onLoadedMetadata={handleLoadedMetadata}
          onPlay={() => setIsPlaying(true)}
          onPause={() => setIsPlaying(false)}
          onEnded={() => setIsPlaying(false)}
          preload="metadata"
        />
      )}

      <div className="player-controls">
        {/* Title */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-2)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', minWidth: 0 }}>
            {isVideo ? <Film size={14} color="var(--color-text-muted)" /> : <Mic size={14} color="var(--color-accent-fg)" />}
            <p className="player-title truncate">{recording.original_filename}</p>
          </div>
          {!isVideo && (
            <span className="badge" style={{ fontSize: '10px', flexShrink: 0 }}>
              Audio
            </span>
          )}
        </div>

        {/* Progress bar */}
        <div
          className="progress-bar"
          ref={progressBarRef}
          onClick={handleProgressClick}
          role="slider"
          aria-label="Playback position"
          aria-valuemin={0}
          aria-valuemax={duration}
          aria-valuenow={currentTime}
        >
          <div className="progress-fill" style={{ width: `${progress}%` }} />
        </div>

        {/* Controls row */}
        <div className="player-row">
          {/* Play/Pause */}
          <button
            className="btn btn-primary btn-icon"
            style={{ width: 36, height: 36, flexShrink: 0 }}
            onClick={togglePlay}
            aria-label={isPlaying ? 'Pause' : 'Play'}
          >
            {isPlaying ? <Pause size={16} fill="currentColor" /> : <Play size={16} fill="currentColor" />}
          </button>

          {/* Time */}
          <span className="time-label">{formatTime(currentTime)}</span>
          <span className="time-label" style={{ color: 'var(--color-text-disabled)' }}>/</span>
          <span className="time-label">{formatTime(duration)}</span>

          <div style={{ flex: 1 }} />

          {/* Volume */}
          <button className="btn btn-ghost btn-icon btn-sm" onClick={toggleMute} aria-label={isMuted ? 'Unmute' : 'Mute'}>
            {isMuted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
          </button>
          <input
            type="range"
            min="0"
            max="1"
            step="0.05"
            value={isMuted ? 0 : volume}
            onChange={handleVolumeChange}
            style={{ width: 'clamp(44px, 18%, 72px)', minWidth: 44, accentColor: 'var(--color-accent)', cursor: 'pointer' }}
            aria-label="Volume"
          />

          {/* Fullscreen for video */}
          {isVideo && (
            <button className="btn btn-ghost btn-icon btn-sm" onClick={handleFullscreen} aria-label="Fullscreen">
              <Maximize2 size={14} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
});

export default MediaPlayer;
