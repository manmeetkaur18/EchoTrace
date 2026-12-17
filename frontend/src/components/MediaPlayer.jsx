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
  FileText,
  ExternalLink,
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

function extractYouTubeVideoId(urlStr) {
  if (!urlStr || typeof urlStr !== 'string') return null;
  try {
    const parsed = new URL(urlStr.trim());
    let host = parsed.hostname.toLowerCase().replace(/^www\./, '');
    if (host.startsWith('m.') || host.startsWith('music.')) {
      const rest = host.replace(/^(m\.|music\.)/, '');
      if (rest === 'youtube.com') host = rest;
    }
    const idRe = /^[A-Za-z0-9_-]{11}$/;
    const parts = parsed.pathname.split('/').filter(Boolean);
    if (host === 'youtu.be') {
      return parts[0] && idRe.test(parts[0]) ? parts[0] : null;
    }
    if (host === 'youtube.com' || host.endsWith('.youtube.com')) {
      if (parsed.pathname === '/watch' || parsed.pathname === '/watch/') {
        const v = parsed.searchParams.get('v');
        return v && idRe.test(v) ? v : null;
      }
      if (parts.length >= 2 && ['shorts', 'embed', 'v', 'live'].includes(parts[0].toLowerCase())) {
        return idRe.test(parts[1]) ? parts[1] : null;
      }
    }
  } catch (_) {}
  return null;
}

function extractTedEmbedUrl(urlStr) {
  if (!urlStr || typeof urlStr !== 'string') return null;
  try {
    const parsed = new URL(urlStr.trim());
    const host = parsed.hostname.toLowerCase().replace(/^www\./, '');
    if (host !== 'ted.com' && !host.endsWith('.ted.com')) return null;
    const parts = parsed.pathname.split('/').filter(Boolean);
    const talksIdx = parts.findIndex((p) => p.toLowerCase() === 'talks');
    if (talksIdx !== -1 && parts[talksIdx + 1]) {
      return `https://embed.ted.com/talks/${parts.slice(talksIdx + 1).join('/')}`;
    }
  } catch (_) {}
  return null;
}

function extractVimeoEmbedUrl(urlStr) {
  if (!urlStr || typeof urlStr !== 'string') return null;
  try {
    const parsed = new URL(urlStr.trim());
    const host = parsed.hostname.toLowerCase().replace(/^www\./, '');
    if (host !== 'vimeo.com' && !host.endsWith('.vimeo.com')) return null;
    const parts = parsed.pathname.split('/').filter(Boolean);
    const vidIdx = parts.findIndex((p) => p === 'video');
    if (vidIdx !== -1 && parts[vidIdx + 1] && /^\d+$/.test(parts[vidIdx + 1])) {
      return `https://player.vimeo.com/video/${parts[vidIdx + 1]}`;
    }
    const numSeg = parts.find((p) => /^\d+$/.test(p));
    if (numSeg) return `https://player.vimeo.com/video/${numSeg}`;
  } catch (_) {}
  return null;
}

const MediaPlayer = forwardRef(function MediaPlayer({ recording, onTimeUpdate, targetSeekTime }, ref) {
  const mediaRef = useRef(null);
  const iframeRef = useRef(null);
  const progressBarRef = useRef(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [isBuffering, setIsBuffering] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [isMuted, setIsMuted] = useState(false);
  const [volume, setVolume] = useState(1);

  const isTranscript = recording?.media_type === 'transcript';
  const ytVideoId = extractYouTubeVideoId(recording?.source_url);
  const tedEmbedUrl = extractTedEmbedUrl(recording?.source_url);
  const vimeoEmbedUrl = extractVimeoEmbedUrl(recording?.source_url);
  const isWaitingOrFailed =
    recording?.status === 'waiting_for_transcript' ||
    recording?.status === 'failed';
  const isEmbeddedYouTube = Boolean(
    ytVideoId &&
    (isTranscript ||
      isWaitingOrFailed ||
      recording?.media_type === 'youtube' ||
      recording?.platform === 'youtube')
  );
  const isEmbeddedTed = Boolean(
    tedEmbedUrl &&
    (isTranscript ||
      isWaitingOrFailed ||
      recording?.media_type === 'ted' ||
      recording?.platform === 'ted')
  );
  const isEmbeddedVimeo = Boolean(
    vimeoEmbedUrl &&
    (isTranscript ||
      isWaitingOrFailed ||
      recording?.media_type === 'vimeo' ||
      recording?.platform === 'vimeo')
  );
  const isEmbeddedMedia = isEmbeddedYouTube || isEmbeddedTed || isEmbeddedVimeo;
  const isVideo = recording?.media_type === 'video';
  const streamUrl =
    recording && !isTranscript && !isEmbeddedMedia
      ? getMediaStreamUrl(recording.recording_id, recording.stream_token)
      : null;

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
      if (isTranscript || isEmbeddedMedia) {
        const safeSec = Math.max(0, Number(seconds) || 0);
        setCurrentTime(safeSec);
        onTimeUpdate?.(safeSec);
        if (ytVideoId && iframeRef.current?.contentWindow) {
          iframeRef.current.contentWindow.postMessage(
            JSON.stringify({ event: 'command', func: 'seekTo', args: [safeSec, true] }),
            '*'
          );
          if (autoPlay) {
            iframeRef.current.contentWindow.postMessage(
              JSON.stringify({ event: 'command', func: 'playVideo', args: [] }),
              '*'
            );
          }
        }
        return;
      }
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
    [getKnownDuration, isEmbeddedMedia, isTranscript, onTimeUpdate, ytVideoId]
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
    if (targetSeekTime != null && (mediaRef.current || isTranscript)) {
      applyAbsoluteSeek(targetSeekTime, { autoPlay: true });
    }
  }, [targetSeekTime, applyAbsoluteSeek, isTranscript]);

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

  if (isTranscript || isEmbeddedMedia) {
    return (
      <div className="media-player">
        {ytVideoId ? (
          <div className="player-video-wrap" style={{ background: '#000' }}>
            <iframe
              ref={iframeRef}
              title={recording.original_filename || 'YouTube Video'}
              src={`https://www.youtube-nocookie.com/embed/${ytVideoId}?enablejsapi=1&rel=0`}
              allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
              allowFullScreen
              style={{ width: '100%', height: '100%', border: 0 }}
            />
          </div>
        ) : isEmbeddedTed ? (
          <div className="player-video-wrap" style={{ background: '#000' }}>
            <iframe
              ref={iframeRef}
              title={recording.original_filename || 'TED Talk Video'}
              src={tedEmbedUrl}
              allow="autoplay; fullscreen; encrypted-media; picture-in-picture"
              allowFullScreen
              style={{ width: '100%', height: '100%', border: 0 }}
            />
          </div>
        ) : isEmbeddedVimeo ? (
          <div className="player-video-wrap" style={{ background: '#000' }}>
            <iframe
              ref={iframeRef}
              title={recording.original_filename || 'Vimeo Video'}
              src={vimeoEmbedUrl}
              allow="autoplay; fullscreen; picture-in-picture"
              allowFullScreen
              style={{ width: '100%', height: '100%', border: 0 }}
            />
          </div>
        ) : (
          <div
            style={{
              padding: 'var(--space-5)',
              display: 'flex',
              alignItems: 'center',
              gap: 'var(--space-3)',
              background: 'var(--color-bg-elevated)',
              borderBottom: '1px solid var(--color-border-subtle)',
            }}
          >
            <FileText size={22} color="var(--color-accent-fg)" />
            <div style={{ minWidth: 0 }}>
              <p className="truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                {recording.original_filename}
              </p>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                Transcript-indexed recording — click any citation or timestamp to review that section.
              </p>
            </div>
          </div>
        )}
        <div className="player-controls" style={{ paddingTop: 'var(--space-3)', paddingBottom: 'var(--space-3)' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-2)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', minWidth: 0 }}>
              <FileText size={14} color="var(--color-accent-fg)" />
              <p className="player-title truncate">{recording.original_filename}</p>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexShrink: 0 }}>
              <span className="badge" style={{ fontSize: '10px' }}>
                {recording?.status === 'waiting_for_transcript' || recording?.status === 'failed'
                  ? 'Embedded Player'
                  : 'Transcript'}
              </span>
              {recording.source_url && (
                <a
                  href={recording.source_url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="btn btn-ghost btn-sm"
                  style={{ fontSize: 'var(--text-xs)', padding: '2px 8px' }}
                >
                  Open Source <ExternalLink size={11} />
                </a>
              )}
            </div>
          </div>
        </div>
      </div>
    );
  }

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
          recording.thumbnail_url ? (
            <div style={{ width: '100%' }}>
              <div className="player-video-wrap" style={{ position: 'relative', background: '#000' }}>
                <img
                  src={recording.thumbnail_url}
                  alt={recording.original_filename || 'Video thumbnail'}
                  style={{ width: '100%', height: '100%', objectFit: 'cover', opacity: 0.48 }}
                />
                <div
                  style={{
                    position: 'absolute',
                    inset: 0,
                    display: 'flex',
                    flexDirection: 'column',
                    alignItems: 'center',
                    justifyContent: 'center',
                    gap: 'var(--space-2)',
                    padding: 'var(--space-4)',
                    textAlign: 'center',
                    background: 'linear-gradient(180deg, rgba(10,12,18,0.35), rgba(10,12,18,0.78))',
                  }}
                >
                  <Film size={24} color="var(--color-danger)" />
                  <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: '#fff' }}>
                    {recording.original_filename || 'Video preview'}
                  </p>
                  <span className="badge badge-failed" style={{ fontSize: 11 }}>
                    Processing failed
                  </span>
                </div>
              </div>
            </div>
          ) : (
            <>
              <Film size={28} color="var(--color-danger)" />
              <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-danger)' }}>
                Processing failed
              </p>
            </>
          )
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
