import React, { useRef, useState, useEffect, useCallback, forwardRef, useImperativeHandle } from 'react';
import {
  Play,
  Pause,
  RotateCcw,
  RotateCw,
  Volume2,
  VolumeX,
  Mic,
  Film,
  Maximize2,
  Loader2,
} from 'lucide-react';
import { getMediaStreamUrl } from '../api';

const SEEK_STEP_SECONDS = 10;

export function computeRelativeSeekTime(currentTime, deltaSeconds, duration) {
  const safeCurrent =
    typeof currentTime === 'number' && Number.isFinite(currentTime) && currentTime >= 0
      ? currentTime
      : 0;
  const rawTarget = safeCurrent + deltaSeconds;
  const clampedMin = Math.max(0, rawTarget);

  if (typeof duration === 'number' && Number.isFinite(duration) && duration > 0) {
    return Math.min(duration, clampedMin);
  }

  return clampedMin;
}

function formatTime(seconds) {
  if (!seconds || isNaN(seconds) || seconds < 0) return '0:00';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

const MediaPlayer = forwardRef(function MediaPlayer({ recording, onTimeUpdate, targetSeekTime }, ref) {
  const mediaRef = useRef(null);
  const progressBarRef = useRef(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isBuffering, setIsBuffering] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isMuted, setIsMuted] = useState(false);
  const [volume, setVolume] = useState(1);

  const isVideo = recording?.media_type === 'video';
  const streamUrl = recording ? getMediaStreamUrl(recording.recording_id, recording.stream_token) : null;

  const getKnownDuration = useCallback(() => {
    const mediaDuration = mediaRef.current?.duration;
    if (typeof mediaDuration === 'number' && Number.isFinite(mediaDuration) && mediaDuration > 0) {
      return mediaDuration;
    }
    if (typeof duration === 'number' && Number.isFinite(duration) && duration > 0) {
      return duration;
    }
    const metaDuration = recording?.duration_seconds;
    if (typeof metaDuration === 'number' && Number.isFinite(metaDuration) && metaDuration > 0) {
      return metaDuration;
    }
    return null;
  }, [duration, recording?.duration_seconds]);

  const applyAbsoluteSeek = useCallback(
    (seconds, { autoPlay = false } = {}) => {
      const el = mediaRef.current;
      if (!el) return;
      const knownDuration = getKnownDuration();
      const safeTarget =
        knownDuration != null
          ? Math.min(knownDuration, Math.max(0, seconds))
          : Math.max(0, seconds);
      el.currentTime = safeTarget;
      setCurrentTime(safeTarget);
      onTimeUpdate?.(safeTarget);
      if (autoPlay) {
        el.play().catch(() => {});
      }
    },
    [getKnownDuration, onTimeUpdate]
  );

  useImperativeHandle(
    ref,
    () => ({
      seekTo: (seconds) => {
        applyAbsoluteSeek(seconds, { autoPlay: true });
      },
    }),
    [applyAbsoluteSeek]
  );

  // Apply external seek
  useEffect(() => {
    if (targetSeekTime != null && mediaRef.current) {
      applyAbsoluteSeek(targetSeekTime, { autoPlay: true });
    }
  }, [targetSeekTime, applyAbsoluteSeek]);

  // Reset on recording change
  useEffect(() => {
    setIsPlaying(false);
    setIsBuffering(false);
    setCurrentTime(0);
    setDuration(recording?.duration_seconds > 0 ? recording.duration_seconds : 0);
    if (mediaRef.current) {
      mediaRef.current.pause();
    }
  }, [recording?.recording_id, recording?.duration_seconds]);

  const handleTimeUpdate = () => {
    const t = mediaRef.current?.currentTime || 0;
    setCurrentTime(t);
    onTimeUpdate?.(t);
  };

  const handleLoadedMetadata = () => {
    const el = mediaRef.current;
    if (!el) return;
    const loadedDur =
      typeof el.duration === 'number' && Number.isFinite(el.duration) && el.duration > 0
        ? el.duration
        : recording?.duration_seconds || 0;
    setDuration(loadedDur);
    setIsBuffering(false);
    if (targetSeekTime != null) {
      applyAbsoluteSeek(targetSeekTime, { autoPlay: true });
    }
  };

  const handleDurationChange = () => {
    const d = mediaRef.current?.duration;
    if (typeof d === 'number' && Number.isFinite(d) && d > 0) {
      setDuration(d);
    }
  };

  const togglePlay = () => {
    const el = mediaRef.current;
    if (!el) return;
    if (!el.paused && !el.ended) {
      el.pause();
    } else {
      el.play().catch(() => {});
    }
  };

  const handleSeekBy = (deltaSeconds) => {
    const el = mediaRef.current;
    if (!el) return;
    const baseTime =
      typeof el.currentTime === 'number' && Number.isFinite(el.currentTime)
        ? el.currentTime
        : currentTime;
    const knownDuration = getKnownDuration();

    // If seeking forward when duration is unknown and media hasn't loaded metadata yet, clamp at 0 unless duration known
    const nextTime =
      deltaSeconds > 0 && knownDuration == null && el.readyState === 0
        ? baseTime
        : computeRelativeSeekTime(baseTime, deltaSeconds, knownDuration);

    el.currentTime = nextTime;
    setCurrentTime(nextTime);
    onTimeUpdate?.(nextTime);
  };

  const toggleMute = () => {
    if (!mediaRef.current) return;
    const nextMuted = !mediaRef.current.muted;
    mediaRef.current.muted = nextMuted;
    setIsMuted(nextMuted);
  };

  const handleProgressClick = (e) => {
    const el = mediaRef.current;
    const knownDuration = getKnownDuration();
    if (!progressBarRef.current || !el || !knownDuration) return;
    const rect = progressBarRef.current.getBoundingClientRect();
    const pct = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    applyAbsoluteSeek(pct * knownDuration);
  };

  const handleVolumeChange = (e) => {
    const v = parseFloat(e.target.value);
    setVolume(v);
    if (mediaRef.current) {
      mediaRef.current.volume = v;
      mediaRef.current.muted = v === 0;
      setIsMuted(v === 0);
    }
  };

  const handleFullscreen = () => {
    if (mediaRef.current?.requestFullscreen) {
      mediaRef.current.requestFullscreen();
    }
  };

  const handlePlayerKeyDown = (e) => {
    const tag = e.target?.tagName?.toLowerCase();
    if (tag === 'input' || tag === 'textarea') return;
    if (e.key === 'ArrowLeft' || e.key === 'j' || e.key === 'J') {
      e.preventDefault();
      handleSeekBy(-SEEK_STEP_SECONDS);
    } else if (e.key === 'ArrowRight' || e.key === 'l' || e.key === 'L') {
      e.preventDefault();
      handleSeekBy(SEEK_STEP_SECONDS);
    } else if (e.key === 'k' || e.key === 'K') {
      e.preventDefault();
      togglePlay();
    }
  };

  const knownDuration = getKnownDuration() || 0;
  const progress = knownDuration > 0 ? Math.min(100, (currentTime / knownDuration) * 100) : 0;

  if (!recording || recording.status !== 'ready') {
    return (
      <div
        className="media-player"
        style={{
          padding: 'var(--space-8)',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 'var(--space-3)',
          minHeight: 160,
        }}
      >
        {!recording ? (
          <>
            <Mic size={28} color="var(--color-text-disabled)" />
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
              Select a recording to begin
            </p>
          </>
        ) : recording.status === 'processing' ? (
          <>
            <div className="spinner spinner-lg" />
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
              Processing recording…
            </p>
          </>
        ) : recording.status === 'failed' ? (
          <>
            <Film size={28} color="var(--color-danger)" />
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-danger)' }}>
              Processing failed
            </p>
          </>
        ) : (
          <>
            <div className="spinner spinner-lg" />
            <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-muted)' }}>
              Preparing…
            </p>
          </>
        )}
      </div>
    );
  }

  return (
    <div className="media-player" onKeyDown={handlePlayerKeyDown}>
      {/* Video display */}
      {isVideo && (
        <div className="player-video-wrap">
          <video
            ref={mediaRef}
            src={streamUrl}
            onTimeUpdate={handleTimeUpdate}
            onLoadedMetadata={handleLoadedMetadata}
            onDurationChange={handleDurationChange}
            onPlay={() => setIsPlaying(true)}
            onPause={() => setIsPlaying(false)}
            onEnded={() => setIsPlaying(false)}
            onSeeking={() => setIsBuffering(true)}
            onSeeked={() => {
              setIsBuffering(false);
              handleTimeUpdate();
            }}
            onWaiting={() => setIsBuffering(true)}
            onCanPlay={() => setIsBuffering(false)}
            onClick={togglePlay}
            preload="metadata"
            style={{ width: '100%', height: '100%', objectFit: 'contain', cursor: 'pointer' }}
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
          onDurationChange={handleDurationChange}
          onPlay={() => setIsPlaying(true)}
          onPause={() => setIsPlaying(false)}
          onEnded={() => setIsPlaying(false)}
          onSeeking={() => setIsBuffering(true)}
          onSeeked={() => {
            setIsBuffering(false);
            handleTimeUpdate();
          }}
          onWaiting={() => setIsBuffering(true)}
          onCanPlay={() => setIsBuffering(false)}
          preload="metadata"
        />
      )}

      <div className="player-controls">
        {/* Title */}
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-2)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', minWidth: 0 }}>
            {isVideo ? (
              <Film size={14} color="var(--color-text-muted)" />
            ) : (
              <Mic size={14} color="var(--color-accent-fg)" />
            )}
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
          aria-valuemax={knownDuration}
          aria-valuenow={currentTime}
        >
          <div className="progress-fill" style={{ width: `${progress}%` }} />
        </div>

        {/* Controls row */}
        <div className="player-row">
          {/* Primary transport group: Back 10s, Play/Pause, Forward 10s */}
          <div className="player-transport">
            <button
              type="button"
              className="btn btn-ghost btn-icon player-skip-btn"
              onClick={() => handleSeekBy(-SEEK_STEP_SECONDS)}
              title="Back 10 seconds"
              aria-label="Back 10 seconds"
            >
              <RotateCcw size={17} />
              <span className="player-skip-num" aria-hidden="true">10</span>
            </button>

            <button
              type="button"
              className="btn btn-primary btn-icon"
              style={{ width: 36, height: 36, flexShrink: 0 }}
              onClick={togglePlay}
              title="Play/Pause"
              aria-label={isPlaying ? 'Pause' : 'Play'}
              aria-pressed={isPlaying}
            >
              {isBuffering ? (
                <Loader2 size={16} style={{ animation: 'spin 1s linear infinite' }} />
              ) : isPlaying ? (
                <Pause size={16} fill="currentColor" />
              ) : (
                <Play size={16} fill="currentColor" />
              )}
            </button>

            <button
              type="button"
              className="btn btn-ghost btn-icon player-skip-btn"
              onClick={() => handleSeekBy(SEEK_STEP_SECONDS)}
              title="Forward 10 seconds"
              aria-label="Forward 10 seconds"
            >
              <RotateCw size={17} />
              <span className="player-skip-num" aria-hidden="true">10</span>
            </button>
          </div>

          {/* Time */}
          <span className="time-label">{formatTime(currentTime)}</span>
          <span className="time-label" style={{ color: 'var(--color-text-disabled)' }}>/</span>
          <span className="time-label">{formatTime(knownDuration)}</span>

          <div style={{ flex: 1 }} />

          {/* Volume */}
          <button
            type="button"
            className="btn btn-ghost btn-icon btn-sm"
            onClick={toggleMute}
            title={isMuted || volume === 0 ? 'Unmute' : 'Mute'}
            aria-label={isMuted || volume === 0 ? 'Unmute' : 'Mute'}
          >
            {isMuted || volume === 0 ? <VolumeX size={15} /> : <Volume2 size={15} />}
          </button>
          <input
            type="range"
            min="0"
            max="1"
            step="0.05"
            value={isMuted ? 0 : volume}
            onChange={handleVolumeChange}
            style={{
              width: 'clamp(44px, 18%, 72px)',
              minWidth: 44,
              accentColor: 'var(--color-accent)',
              cursor: 'pointer',
            }}
            aria-label="Volume"
          />

          {/* Fullscreen for video */}
          {isVideo && (
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={handleFullscreen}
              title="Fullscreen"
              aria-label="Fullscreen"
            >
              <Maximize2 size={14} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
});

export default MediaPlayer;
