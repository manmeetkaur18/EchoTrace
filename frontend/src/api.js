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

export async function authFetch(url, options = {}) {
  const headers = new Headers(options.headers || {});
  const token = getStoredAuthToken();
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  try {
    return await fetch(url, {
      ...options,
      headers,
      credentials: 'include',
    });
  } catch (netErr) {
    console.error('Network or CORS request failed for', url, netErr);
    const err = new Error(
      'Unable to reach the EchoTrace service. Please verify the backend is running, allowed for this site (CORS), and awake if hosted on Render.'
    );
    err.isNetworkError = true;
    err.cause = netErr;
    throw err;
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

/**
 * Uploads an audio or video file via streaming multipart XHR with real progress updates.
 * Never buffers the entire file payload manually in JS memory beyond browser FormData streaming.
 */
export function uploadMediaFile(file, { onProgress, signal } = {}) {
  return new Promise((resolve, reject) => {
    const formData = new FormData();
    formData.append('file', file);

    const url = `${API_BASE_URL}/media/upload?async_process=true`;
    const xhr = new XMLHttpRequest();
    xhr.open('POST', url, true);
    xhr.withCredentials = true;
    xhr.timeout = 0; // Allow large multi-hundred-MB local uploads to complete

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
      if (!onProgress) return;
      if (event.lengthComputable && event.total > 0) {
        const percent = Math.min(100, Math.round((event.loaded / event.total) * 100));
        onProgress({ loaded: event.loaded, total: event.total, percent });
      }
    };

    xhr.onload = () => {
      cleanupAbort();
      let payload = null;
      try {
        payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
      } catch (_) {}

      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.({ loaded: file.size, total: file.size, percent: 100 });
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
        message = `Upload failed on server (HTTP ${xhr.status}). Please check backend logs.`;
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
 * Inspects a URL on the backend to detect platform, title, thumbnail, duration, and support status.
 */
export async function previewMediaUrl(url, requestedEpisode = null) {
  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/media/url/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, requested_episode: requestedEpisode }),
    });
  } catch (netErr) {
    console.error('URL preview fetch failed:', netErr);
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
export async function ingestMediaUrl(url, requestedEpisode = null, force = false) {
  let res;
  try {
    res = await authFetch(`${API_BASE_URL}/media/url?async_process=true`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, requested_episode: requestedEpisode, force }),
    });
  } catch (netErr) {
    console.error('URL ingest fetch failed:', netErr);
    throw new Error('Connection failed while importing that link. Please try again.');
  }

  if (!res.ok) {
    throw await parseApiError(res, 'Failed to import link');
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
