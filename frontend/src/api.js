/**
 * EchoTrace Frontend API Client
 * Connects to the FastAPI backend without exposing any credentials or secrets.
 */

const AUTH_TOKEN_STORAGE_KEY = 'echotrace_auth_token';

export function resolveApiBaseUrl(
  rawEnvValue = '',
  isDev = typeof import.meta !== 'undefined' && import.meta.env ? Boolean(import.meta.env.DEV) : false,
  loc = typeof window !== 'undefined' ? window.location : null
) {
  const rawEnv = (rawEnvValue || '').trim();
  if (rawEnv) {
    const withProtocol = /^https?:\/\//i.test(rawEnv) ? rawEnv : `https://${rawEnv}`;
    return withProtocol.replace(/\/+$/, '');
  }

  if (isDev) {
    if (loc) {
      const port = loc.port;
      if (port === '5174' || port === '5173' || !port) {
        return '';
      }
      return `http://${loc.hostname}:8000`;
    }
    return '';
  }

  // Production build without configured VITE_API_BASE_URL / VITE_API_URL
  if (loc && typeof console !== 'undefined') {
    console.error(
      'EchoTrace configuration warning: VITE_API_BASE_URL (or VITE_API_URL) is not set for this production build.'
    );
  }
  return '';
}

function getApiBaseUrl() {
  const rawEnv =
    typeof import.meta !== 'undefined' && import.meta.env
      ? (import.meta.env.VITE_API_BASE_URL || import.meta.env.VITE_API_URL || '')
      : '';
  const isDev = typeof import.meta !== 'undefined' && import.meta.env ? Boolean(import.meta.env.DEV) : false;
  return resolveApiBaseUrl(rawEnv, isDev, typeof window !== 'undefined' ? window.location : null);
}

const API_BASE_URL = getApiBaseUrl();

export { API_BASE_URL };

export function getStoredAuthToken() {
  try {
    return localStorage.getItem(AUTH_TOKEN_STORAGE_KEY) || '';
  } catch (_) {
    return '';
  }
}

export function setStoredAuthToken(token) {
  try {
    if (token) {
      localStorage.setItem(AUTH_TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(AUTH_TOKEN_STORAGE_KEY);
    }
  } catch (_) {}
}

const DEFAULT_FETCH_TIMEOUT_MS = 45000;

export async function authFetch(url, options = {}) {
  const { timeoutMs = DEFAULT_FETCH_TIMEOUT_MS, signal: externalSignal, ...fetchOpts } = options;
  const headers = new Headers(fetchOpts.headers || {});
  const token = getStoredAuthToken();
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }

  const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
  let timedOut = false;
  let timeoutId = null;
  const onExternalAbort = () => controller?.abort();

  if (controller) {
    if (externalSignal?.aborted) {
      controller.abort();
    } else if (externalSignal) {
      externalSignal.addEventListener('abort', onExternalAbort, { once: true });
    }
    if (timeoutMs > 0) {
      timeoutId = setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, timeoutMs);
    }
  }

  try {
    return await fetch(url, {
      ...fetchOpts,
      headers,
      credentials: 'include',
      signal: controller ? controller.signal : externalSignal,
    });
  } catch (netErr) {
    if (timedOut) {
      const err = new Error(
        `Request timed out after ${Math.round(timeoutMs / 1000)}s while contacting EchoTrace. If an import was queued, check My Recordings for status.`
      );
      err.isTimeoutError = true;
      err.isNetworkError = true;
      throw err;
    }
    console.error('Network or CORS request failed for', url, netErr);
    const err = new Error(
      'Unable to reach the EchoTrace service. Please verify the backend is running, allowed for this site (CORS), and awake if hosted on Render.'
    );
    err.isNetworkError = true;
    err.cause = netErr;
    throw err;
  } finally {
    if (timeoutId) clearTimeout(timeoutId);
    if (externalSignal) externalSignal.removeEventListener('abort', onExternalAbort);
  }
}

async function parseApiError(res, fallbackMessage) {
  let errDetail = fallbackMessage;
  try {
    const errJson = await res.json();
    if (errJson?.detail) {
      errDetail = typeof errJson.detail === 'string' ? errJson.detail : JSON.stringify(errJson.detail);
    }
  } catch (_) {}
  const err = new Error(errDetail);
  err.status = res.status;
  if (res.status === 401) {
    setStoredAuthToken('');
  }
  return err;
}

/**
 * Health check to verify backend connectivity.
 */
export async function checkBackendHealth() {
  try {
    const res = await fetch(`${API_BASE_URL}/health`);
    if (!res.ok) return false;
    const data = await res.json();
    return data.status === 'healthy';
  } catch (err) {
    console.error('Backend health check error:', err);
    return false;
  }
}

/**
 * Fetches intentionally public product overview, capabilities, and labeled demo data.
 */
export async function fetchPublicOverview() {
  const res = await fetch(`${API_BASE_URL}/api/public/overview`);
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to load public overview');
  }
  return await res.json();
}

/**
 * Auth: Sign up a new account.
 */
export async function signupAccount({ name, email, password }) {
  const res = await authFetch(`${API_BASE_URL}/api/auth/signup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name, email, password }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to create account');
  }
  const data = await res.json();
  if (data.access_token) {
    setStoredAuthToken(data.access_token);
  }
  return data;
}

/**
 * Auth: Sign in to an existing account.
 */
export async function loginAccount({ email, password }) {
  const res = await authFetch(`${API_BASE_URL}/api/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email, password }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Invalid email or password');
  }
  const data = await res.json();
  if (data.access_token) {
    setStoredAuthToken(data.access_token);
  }
  return data;
}

/**
 * Auth: Log out of current session.
 */
export async function logoutAccount() {
  try {
    await authFetch(`${API_BASE_URL}/api/auth/logout`, { method: 'POST' });
  } catch (_) {
  } finally {
    setStoredAuthToken('');
  }
}

/**
 * Auth: Inspect active session. Returns user profile dict or null if unauthenticated.
 */
export async function fetchCurrentUser() {
  try {
    const res = await authFetch(`${API_BASE_URL}/api/auth/me`);
    if (res.status === 401) {
      setStoredAuthToken('');
      return null;
    }
    if (!res.ok) {
      return null;
    }
    return await res.json();
  } catch (_) {
    return null;
  }
}

/**
 * Auth: Request password reset instructions for an email address.
 */
export async function requestPasswordReset(email) {
  const res = await authFetch(`${API_BASE_URL}/api/auth/forgot-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ email }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Could not process password reset request.');
  }
  return await res.json();
}

/**
 * Auth: Update the current user's display name.
 */
export async function updateUserProfile({ name }) {
  const res = await authFetch(`${API_BASE_URL}/api/auth/me`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Could not update your profile.');
  }
  return await res.json();
}

/**
 * Auth: Change password for the signed-in user and refresh the active session.
 */
export async function changeUserPassword({ currentPassword, newPassword }) {
  const res = await authFetch(`${API_BASE_URL}/api/auth/change-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Could not update your password.');
  }
  const data = await res.json();
  if (data.access_token) {
    setStoredAuthToken(data.access_token);
  }
  return data;
}

/**
 * Auth: Return active session count for the current user.
 */
export async function fetchSessionSummary() {
  const res = await authFetch(`${API_BASE_URL}/api/auth/sessions/summary`);
  if (!res.ok) {
    throw await parseApiError(res, 'Could not load session details.');
  }
  return await res.json();
}

/**
 * Auth: Sign out all other active sessions while staying signed in here.
 */
export async function logoutOtherSessions() {
  const res = await authFetch(`${API_BASE_URL}/api/auth/logout-other-sessions`, {
    method: 'POST',
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Could not sign out other devices.');
  }
  return await res.json();
}

/**
 * Auth: Verify whether a password reset token is valid and active.
 */
export async function verifyResetToken(token) {
  const params = new URLSearchParams({ token: token || '' });
  const res = await authFetch(`${API_BASE_URL}/api/auth/verify-reset-token?${params.toString()}`);
  if (!res.ok) {
    throw await parseApiError(res, 'This password reset link is invalid or has expired.');
  }
  return await res.json();
}

/**
 * Auth: Complete password reset with token and new password.
 */
export async function resetPasswordWithToken(token, newPassword) {
  const res = await authFetch(`${API_BASE_URL}/api/auth/reset-password`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ token, new_password: newPassword }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Could not reset password.');
  }
  setStoredAuthToken('');
  return await res.json();
}

const CHUNKED_UPLOAD_THRESHOLD_BYTES = 15 * 1024 * 1024; // 15 MB single-stream cutoff (safe across mobile + Cloudflare 100s timeout)
const DEFAULT_CHUNK_SIZE_BYTES = 6 * 1024 * 1024; // 6 MB chunks keep Render 512 MB RAM safe and avoid proxy request timeouts
const MAX_UPLOAD_CONCURRENCY = 2; // 2 concurrent streams balance WAN RTT pipelining with memory/disk safety

function resolveAdaptiveUploadStrategy(fileSize) {
  const conn = typeof navigator !== 'undefined' ? navigator.connection || navigator.mozConnection || navigator.webkitConnection : null;
  const eff = conn?.effectiveType || '';
  if (eff === 'slow-2g' || eff === '2g') {
    return { chunkSizeBytes: 3 * 1024 * 1024, concurrency: 1 };
  }
  if (eff === '3g' || fileSize <= 40 * 1024 * 1024) {
    return { chunkSizeBytes: 5 * 1024 * 1024, concurrency: eff === '3g' ? 1 : MAX_UPLOAD_CONCURRENCY };
  }
  return { chunkSizeBytes: DEFAULT_CHUNK_SIZE_BYTES, concurrency: MAX_UPLOAD_CONCURRENCY };
}

function _sendFormDataXhr({ url, formData, onProgressBytes, signal }) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url, true);
    xhr.withCredentials = true;
    xhr.timeout = 180000; // 3 minute safety timeout per upload request / chunk (handles slower mobile/broadband uplinks)

    const token = getStoredAuthToken();
    if (token) {
      xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    }

    const cleanupAbort = () => {
      if (signal) {
        signal.removeEventListener('abort', handleAbort);
      }
    };

    const handleAbort = () => {
      xhr.abort();
    };

    if (signal) {
      if (signal.aborted) {
        const abortErr = new Error('Upload cancelled.');
        abortErr.isAborted = true;
        reject(abortErr);
        return;
      }
      signal.addEventListener('abort', handleAbort);
    }

    xhr.upload.onprogress = (event) => {
      if (onProgressBytes && event.lengthComputable) {
        onProgressBytes(event.loaded, event.total);
      }
    };

    xhr.onload = () => {
      cleanupAbort();
      let payload = null;
      try {
        payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch (_) {}

      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(payload || {});
        return;
      }

      let message = 'Failed to upload media.';
      if (payload?.detail) {
        message = typeof payload.detail === 'string' ? payload.detail : JSON.stringify(payload.detail);
      } else if (xhr.status === 413) {
        message = 'File size exceeds the server maximum upload limit.';
      } else if (xhr.status === 401) {
        setStoredAuthToken('');
        message = 'Your session expired. Please sign in again and retry the upload.';
      } else if (xhr.status >= 500) {
        message = `Upload failed on server (HTTP ${xhr.status}). Please try again.`;
      }

      const err = new Error(message);
      err.status = xhr.status;
      reject(err);
    };

    xhr.onerror = () => {
      cleanupAbort();
      console.error('Upload XHR network/CORS error for', url);
      const err = new Error(
        'Connection lost while uploading media. Ensure the backend server is reachable and check file format/size.'
      );
      err.isNetworkError = true;
      reject(err);
    };

    xhr.onabort = () => {
      cleanupAbort();
      const err = new Error('Upload cancelled.');
      err.isAborted = true;
      reject(err);
    };

    xhr.ontimeout = () => {
      cleanupAbort();
      const err = new Error('Upload timed out before completing.');
      reject(err);
    };

    xhr.send(formData);
  });
}

/**
 * Uploads an audio or video file with real progress updates and concurrent chunk streaming.
 * Files <= 24 MB stream directly in one request; larger files stream in parallel adaptive
 * chunks (up to 3 concurrent XHRs) and immediately return once uploaded so processing
 * runs independently in the background worker.
 */
export async function uploadMediaFile(file, { onProgress, signal } = {}) {
  if (!file) {
    throw new Error('Please select a file to upload.');
  }

  const startedAt = Date.now();
  let highestPercent = 0;

  const emitProgress = (loadedBytes, phase = 'uploading') => {
    if (!onProgress) return;
    const boundedLoaded = Math.max(0, Math.min(file.size, loadedBytes));
    const elapsedSec = Math.max(0.15, (Date.now() - startedAt) / 1000);
    const bytesPerSecond = boundedLoaded > 0 ? boundedLoaded / elapsedSec : 0;
    const remainingBytes = Math.max(0, file.size - boundedLoaded);
    const etaSeconds = bytesPerSecond > 0 ? remainingBytes / bytesPerSecond : null;
    const rawPct =
      phase === 'upload_completed'
        ? 100
        : file.size > 0
          ? Math.min(99, Math.round((boundedLoaded / file.size) * 100))
          : 0;
    if (rawPct > highestPercent) highestPercent = rawPct;
    onProgress({
      loaded: phase === 'upload_completed' ? file.size : boundedLoaded,
      total: file.size,
      percent: phase === 'upload_completed' ? 100 : highestPercent,
      phase,
      bytesPerSecond,
      etaSeconds,
    });
  };

  if (file.size <= CHUNKED_UPLOAD_THRESHOLD_BYTES) {
    let attempt = 0;
    while (true) {
      try {
        const formData = new FormData();
        formData.append('file', file);
        const result = await _sendFormDataXhr({
          url: `${API_BASE_URL}/media/upload?async_process=true`,
          formData,
          signal,
          onProgressBytes: (loaded, total) => {
            const effectiveTotal = total > 0 ? total : file.size;
            const scaled = effectiveTotal > 0 ? Math.round((loaded / effectiveTotal) * file.size) : loaded;
            emitProgress(Math.min(file.size - 1, scaled), 'uploading');
          },
        });
        emitProgress(file.size, 'upload_completed');
        return result;
      } catch (err) {
        const retryable =
          !err?.isAborted &&
          (err?.isNetworkError || (err?.status >= 502 && err?.status <= 524));
        if (retryable && attempt < 2) {
          attempt += 1;
          await new Promise((r) => setTimeout(r, 1500 * attempt));
          continue;
        }
        throw err;
      }
    }
  }

  const { chunkSizeBytes, concurrency } = resolveAdaptiveUploadStrategy(file.size);

  // Multi-part concurrent chunked upload for large files (> 15 MB)
  // Uses a 90s timeout on init so Render free-tier cold-start spin-up (50-60s) wakes cleanly.
  const initRes = await authFetch(`${API_BASE_URL}/media/upload/init`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      filename: file.name,
      file_size: file.size,
      chunk_size: chunkSizeBytes,
    }),
    timeoutMs: 90000,
    signal,
  });
  if (!initRes.ok) {
    throw await parseApiError(initRes, 'Failed to start chunked upload');
  }

  const { upload_id: uploadId, chunk_size: chunkSize, total_chunks: totalChunks } = await initRes.json();

  const cleanupRemoteChunks = () => {
    authFetch(`${API_BASE_URL}/media/upload/${encodeURIComponent(uploadId)}`, {
      method: 'DELETE',
    }).catch(() => {});
  };

  try {
    const chunkLoadedBytes = new Array(totalChunks).fill(0);
    let nextIdx = 0;

    const reportAggregate = () => {
      let sum = 0;
      for (let i = 0; i < totalChunks; i += 1) {
        sum += chunkLoadedBytes[i];
      }
      emitProgress(sum, 'uploading');
    };

    const uploadSingleChunk = async (idx) => {
      if (signal?.aborted) {
        const abortErr = new Error('Upload cancelled.');
        abortErr.isAborted = true;
        throw abortErr;
      }

      const start = idx * chunkSize;
      const end = Math.min(file.size, start + chunkSize);
      const blob = file.slice(start, end);
      const chunkBytes = end - start;

      let attempt = 0;
      while (true) {
        try {
          const formData = new FormData();
          formData.append('upload_id', uploadId);
          formData.append('chunk_index', String(idx));
          formData.append('file', blob, `${file.name}.part${idx}`);

          await _sendFormDataXhr({
            url: `${API_BASE_URL}/media/upload/chunk`,
            formData,
            signal,
            onProgressBytes: (loaded, total) => {
              const partLoaded = total > 0 ? Math.min(chunkBytes, Math.round((loaded / total) * chunkBytes)) : Math.min(chunkBytes, loaded);
              chunkLoadedBytes[idx] = Math.max(chunkLoadedBytes[idx], partLoaded);
              reportAggregate();
            },
          });
          chunkLoadedBytes[idx] = chunkBytes;
          reportAggregate();
          return;
        } catch (chunkErr) {
          const retryable =
            !chunkErr?.isAborted &&
            (chunkErr?.isNetworkError || (chunkErr?.status >= 502 && chunkErr?.status <= 524));
          if (retryable && attempt < 2) {
            attempt += 1;
            chunkLoadedBytes[idx] = 0;
            await new Promise((r) => setTimeout(r, 800 * attempt));
            continue;
          }
          throw chunkErr;
        }
      }
    };

    const workerCount = Math.min(concurrency, totalChunks);
    const workers = Array.from({ length: workerCount }, async () => {
      while (true) {
        if (signal?.aborted) {
          const abortErr = new Error('Upload cancelled.');
          abortErr.isAborted = true;
          throw abortErr;
        }
        const idx = nextIdx;
        nextIdx += 1;
        if (idx >= totalChunks) return;
        await uploadSingleChunk(idx);
      }
    });

    await Promise.all(workers);

    emitProgress(file.size, 'finalizing');

    const completeRes = await authFetch(`${API_BASE_URL}/media/upload/complete?async_process=true`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ upload_id: uploadId }),
      timeoutMs: 120000,
      signal,
    });
    if (!completeRes.ok) {
      throw await parseApiError(completeRes, 'Failed to finalize uploaded file');
    }

    const finalPayload = await completeRes.json();
    emitProgress(file.size, 'upload_completed');
    return finalPayload;
  } catch (err) {
    cleanupRemoteChunks();
    throw err;
  }
}

/**
 * Inspects a URL on the backend to detect platform, title, thumbnail, duration, and support status.
 */
export async function previewMediaUrl(url, requestedEpisode = null) {
  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/media/url/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, requested_episode: requestedEpisode }),
      timeoutMs: 35000,
    });
  } catch (netErr) {
    console.error('URL preview fetch failed:', netErr);
    if (netErr?.isTimeoutError) {
      throw new Error('Metadata preview timed out. Click Import to queue background processing directly.');
    }
    throw new Error('Connection failed while inspecting URL.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Could not inspect URL');
  }

  return await res.json();
}

/**
 * Ingests media from a supported video URL, direct audio/video URL, or podcast RSS feed.
 */
export async function ingestMediaUrl(url, requestedEpisode = null, force = false, options = {}) {
  const { youtubeOauthToken = null, embedOnly = false } = options || {};
  const payload = { url, requested_episode: requestedEpisode, force };
  if (youtubeOauthToken && youtubeOauthToken.trim()) {
    payload.youtube_oauth_token = youtubeOauthToken.trim();
  }
  if (embedOnly) {
    payload.embed_only = true;
  }

  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/media/url?async_process=true`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      timeoutMs: 30000,
    });
  } catch (netErr) {
    console.error('URL ingest fetch failed:', netErr);
    if (netErr?.isTimeoutError) {
      throw netErr;
    }
    throw new Error('Connection failed while importing that link. Please try again.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to import link');
  }

  return await res.json();
}

/**
 * Imports a timestamped or plain-text transcript (.srt, .vtt, .txt, .json, or pasted YouTube transcript),
 * optionally linked to a source URL (such as YouTube) for title, thumbnail, and embedded playback.
 */
export async function importTranscript({ file = null, transcriptText = '', title = '', sourceUrl = '', recordingId = null }) {
  const formData = new FormData();
  if (file) {
    formData.append('file', file);
  }
  if (transcriptText && transcriptText.trim()) {
    formData.append('transcript_text', transcriptText.trim());
  }
  if (title && title.trim()) {
    formData.append('title', title.trim());
  }
  if (sourceUrl && sourceUrl.trim()) {
    formData.append('source_url', sourceUrl.trim());
  }
  if (recordingId && recordingId.trim()) {
    formData.append('recording_id', recordingId.trim());
  }

  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/media/transcript?async_process=true`, {
      method: 'POST',
      body: formData,
    });
  } catch (netErr) {
    console.error('Transcript import fetch failed:', netErr);
    throw new Error('Connection failed while importing transcript. Please try again.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to import transcript');
  }

  return await res.json();
}

/**
 * Retries a failed URL-based recording ingestion safely in place.
 */
export async function retryRecording(recordingId) {
  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}/retry?async_process=true`, {
      method: 'POST',
    });
  } catch (netErr) {
    console.error('Retry fetch failed:', netErr);
    throw new Error('Connection failed while retrying ingestion.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to retry ingestion');
  }

  return await res.json();
}

/**
 * Lists recordings owned by the authenticated user.
 */
export async function listRecordings() {
  const res = await authFetch(`${API_BASE_URL}/media/recordings`);
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to fetch recordings list');
  }
  return await res.json();
}

/**
 * Polls the current processing status of an owned recording.
 */
export async function getRecordingStatus(recordingId) {
  const res = await authFetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}/status`);
  if (!res.ok) {
    throw await parseApiError(res, `Failed to fetch status for recording ${recordingId}`);
  }
  return await res.json();
}

/**
 * Fetches timestamped transcript chunks for an owned ready recording.
 */
export async function getRecordingTranscript(recordingId) {
  const res = await authFetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}/transcript`);
  if (!res.ok) {
    throw await parseApiError(res, `Failed to fetch transcript for recording ${recordingId}`);
  }
  return await res.json();
}

/**
 * Deletes an owned recording, its metadata, media files, and vector chunks.
 */
export async function deleteRecording(recordingId) {
  const res = await authFetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}`, {
    method: 'DELETE',
  });

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to delete recording');
  }

  return await res.json();
}

/**
 * Returns the direct media streaming URL for audio/video playback with HTTP Range support.
 * Includes scoped stream token when available so cross-origin <video>/<audio> works without 3rd-party cookies.
 */
export function getMediaStreamUrl(recordingId, streamToken = null) {
  const base = `${API_BASE_URL}/media/stream/${encodeURIComponent(recordingId)}`;
  if (streamToken) {
    return `${base}?st=${encodeURIComponent(streamToken)}`;
  }
  return base;
}

/**
 * Queries indexed transcripts using the evidence-grounded RAG endpoint.
 */
export async function askRAGQuestion(query, recordingId = null, topK = 5) {
  const payload = {
    query,
    top_k: topK,
  };
  if (recordingId) {
    payload.recording_id = recordingId;
  }

  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/api/rag/ask`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  } catch (netErr) {
    console.error('RAG query fetch failed:', netErr);
    throw new Error('Connection failed while generating your answer. Please ensure EchoTrace is online.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to generate answer');
  }

  return await res.json();
}

/**
 * Searches matching transcript sections using exact phrase + semantic vector retrieval.
 */
export async function searchTranscriptSections(query, recordingId = null, topK = 10) {
  const payload = {
    query,
    top_k: topK,
  };
  if (recordingId) {
    payload.recording_id = recordingId;
  }

  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/api/rag/search`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  } catch (netErr) {
    console.error('Transcript search failed:', netErr);
    throw new Error('Connection failed while searching transcripts. Please try again.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to search transcripts');
  }

  return await res.json();
}

/**
 * Fetches persistent chronological Q&A history for an owned recording.
 */
export async function getRAGHistory(recordingId, limit = 100, offset = 0) {
  let res;
  try {
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
    });
    res = await authFetch(
      `${API_BASE_URL}/api/rag/history/${encodeURIComponent(recordingId)}?${params.toString()}`
    );
  } catch (netErr) {
    console.error('Failed to fetch RAG history:', netErr);
    throw new Error('Could not load saved Q&A history. Please check that the backend is running.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to load Q&A history');
  }

  return await res.json();
}

/**
 * Deletes a single persisted Q&A history entry by ID.
 */
export async function deleteRAGHistoryItem(historyId) {
  const res = await authFetch(`${API_BASE_URL}/api/rag/history/${encodeURIComponent(historyId)}`, {
    method: 'DELETE',
  });

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to delete Q&A history entry');
  }

  return await res.json();
}

/**
 * Clears all persisted Q&A history for an owned recording without removing its transcript or vectors.
 */
export async function clearRecordingRAGHistory(recordingId) {
  const res = await authFetch(
    `${API_BASE_URL}/api/rag/history/recording/${encodeURIComponent(recordingId)}`,
    { method: 'DELETE' }
  );

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to clear Q&A history');
  }

  return await res.json();
}

/**
 * Checks whether backend Google OAuth 2.0 for owner-managed YouTube captions is configured/connected.
 */
export async function getYouTubeOAuthStatus() {
  const res = await authFetch(`${API_BASE_URL}/api/auth/youtube/status`);
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to inspect YouTube caption authorization status');
  }
  return await res.json();
}

/**
 * Requests a Google OAuth 2.0 authorization URL (for videos the user owns/manages).
 */
export async function getYouTubeAuthorizeUrl(nextPath = '/settings') {
  const params = new URLSearchParams({ next_path: nextPath });
  const res = await authFetch(`${API_BASE_URL}/api/auth/youtube/authorize?${params.toString()}`);
  if (!res.ok) {
    throw await parseApiError(res, 'Google YouTube OAuth is not available');
  }
  return await res.json();
}

/**
 * Disconnects stored backend Google OAuth credentials for the signed-in EchoTrace user.
 */
export async function disconnectYouTubeOAuth() {
  const res = await authFetch(`${API_BASE_URL}/api/auth/youtube/disconnect`, {
    method: 'POST',
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to disconnect Google account');
  }
  return await res.json();
}

/**
 * Queries the EchoTrace Student Study Mode AI tutor.
 */
export async function askStudyQuestion({
  query,
  subject = 'auto',
  sourceIds = [],
  recordingIds = [],
  sourceMode = 'auto',
  includeReferences = null,
  sessionId = 'default',
}) {
  const res = await authFetch(`${API_BASE_URL}/api/study/ask`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    timeoutMs: 90000,
    body: JSON.stringify({
      query,
      subject,
      source_ids: sourceIds,
      recording_ids: recordingIds,
      source_mode: sourceMode,
      include_references: includeReferences,
      session_id: sessionId,
    }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Study Mode could not generate an answer');
  }
  return await res.json();
}

export async function getStudyHistory(sessionId = 'default', limit = 50, offset = 0) {
  const params = new URLSearchParams({
    session_id: sessionId,
    limit: String(limit),
    offset: String(offset),
  });
  const res = await authFetch(`${API_BASE_URL}/api/study/history?${params.toString()}`);
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to load Study Mode history');
  }
  return await res.json();
}

export async function clearStudyHistory(sessionId = 'default') {
  const params = new URLSearchParams({ session_id: sessionId });
  const res = await authFetch(`${API_BASE_URL}/api/study/history?${params.toString()}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to clear Study Mode conversation');
  }
  return await res.json();
}

export async function deleteStudyHistoryItem(messageId) {
  const res = await authFetch(`${API_BASE_URL}/api/study/history/${encodeURIComponent(messageId)}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to delete Study Mode message');
  }
  return await res.json();
}

export async function listStudySources() {
  const res = await authFetch(`${API_BASE_URL}/api/study/sources`);
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to load study materials');
  }
  return await res.json();
}

export async function uploadStudySource(file, title = null) {
  const formData = new FormData();
  formData.append('file', file);
  if (title) {
    formData.append('title', title);
  }
  const res = await authFetch(`${API_BASE_URL}/api/study/sources/upload`, {
    method: 'POST',
    timeoutMs: 90000,
    body: formData,
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to upload study material');
  }
  return await res.json();
}

export async function createPastedStudyNote(title, content) {
  const res = await authFetch(`${API_BASE_URL}/api/study/sources/note`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ title, content }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to save pasted study note');
  }
  return await res.json();
}

export async function deleteStudySource(sourceId) {
  const res = await authFetch(`${API_BASE_URL}/api/study/sources/${encodeURIComponent(sourceId)}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to delete study material');
  }
  return await res.json();
}

export async function getStudySessionSources(sessionId = 'default') {
  const params = new URLSearchParams({ session_id: sessionId });
  const res = await authFetch(`${API_BASE_URL}/api/study/session/sources?${params.toString()}`);
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to load study session sources');
  }
  return await res.json();
}

export async function attachStudySessionSource(sourceKind, refId, sessionId = 'default') {
  const res = await authFetch(`${API_BASE_URL}/api/study/session/sources`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId,
      source_kind: sourceKind,
      ref_id: refId,
    }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to attach learning source');
  }
  return await res.json();
}

export async function replaceStudySessionSource(oldKind, oldRefId, newKind, newRefId, sessionId = 'default') {
  const res = await authFetch(`${API_BASE_URL}/api/study/session/sources/replace`, {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      session_id: sessionId,
      old_kind: oldKind,
      old_ref_id: oldRefId,
      new_kind: newKind,
      new_ref_id: newRefId,
    }),
  });
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to replace learning source');
  }
  return await res.json();
}

export async function detachStudySessionSource(sourceKind, refId, sessionId = 'default') {
  const params = new URLSearchParams({ session_id: sessionId });
  const res = await authFetch(
    `${API_BASE_URL}/api/study/session/sources/${encodeURIComponent(sourceKind)}/${encodeURIComponent(refId)}?${params.toString()}`,
    { method: 'DELETE' }
  );
  if (!res.ok) {
    throw await parseApiError(res, 'Failed to detach learning source');
  }
  return await res.json();
}
