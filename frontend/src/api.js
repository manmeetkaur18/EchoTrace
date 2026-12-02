/**
 * EchoTrace Frontend API Client
 * Connects to the FastAPI backend without exposing any credentials or secrets.
 */

function getApiBaseUrl() {
  const envUrl = import.meta.env.VITE_API_BASE_URL;
  if (envUrl) {
    return envUrl.replace(/\/+$/, '');
  }
  // When running in browser on dev server (port 5173) or same-origin,
  // return empty string so requests use the Vite reverse proxy.
  // This completely eliminates CORS issues and LAN/IP routing mismatch.
  if (typeof window !== 'undefined' && window.location) {
    const port = window.location.port;
    if (port === '5173' || !port) {
      return '';
    }
    const host = window.location.hostname;
    return `http://${host}:8000`;
  }
  return 'http://localhost:8000';
}

const API_BASE_URL = getApiBaseUrl();

export { API_BASE_URL };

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
 * Uploads an audio or video file to trigger the ingestion pipeline.
 */
export async function uploadMediaFile(file) {
  const formData = new FormData();
  formData.append('file', file);

  let res;
  try {
    res = await fetch(`${API_BASE_URL}/media/upload?async_process=true`, {
      method: 'POST',
      body: formData,
    });
  } catch (netErr) {
    console.error('Upload fetch failed:', netErr);
    throw new Error('Connection failed while uploading media. Please ensure the backend is running and the file is under 100 MB.');
  }

  if (!res.ok) {
    let errDetail = 'Failed to upload media';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Inspects a URL on the backend to detect platform, title, thumbnail, duration, and support status.
 */
export async function previewMediaUrl(url, requestedEpisode = null) {
  let res;
  try {
    res = await fetch(`${API_BASE_URL}/media/url/preview`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, requested_episode: requestedEpisode }),
    });
  } catch (netErr) {
    console.error('URL preview fetch failed:', netErr);
    throw new Error('Connection failed while inspecting URL.');
  }

  if (!res.ok) {
    let errDetail = 'Could not inspect URL';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Ingests media from a supported video URL, direct audio/video URL, or podcast RSS feed.
 */
export async function ingestMediaUrl(url, requestedEpisode = null, force = false) {
  let res;
  try {
    res = await fetch(`${API_BASE_URL}/media/url?async_process=true`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ url, requested_episode: requestedEpisode, force }),
    });
  } catch (netErr) {
    console.error('URL ingest fetch failed:', netErr);
    throw new Error('Connection failed while requesting URL ingestion.');
  }

  if (!res.ok) {
    let errDetail = 'Failed to ingest URL';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Retries a failed URL-based recording ingestion safely in place.
 */
export async function retryRecording(recordingId) {
  let res;
  try {
    res = await fetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}/retry?async_process=true`, {
      method: 'POST',
    });
  } catch (netErr) {
    console.error('Retry fetch failed:', netErr);
    throw new Error('Connection failed while retrying ingestion.');
  }

  if (!res.ok) {
    let errDetail = 'Failed to retry ingestion';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Lists all uploaded recordings and their statuses.
 */
export async function listRecordings() {
  const res = await fetch(`${API_BASE_URL}/media/recordings`);
  if (!res.ok) {
    throw new Error('Failed to fetch recordings list');
  }
  return await res.json();
}

/**
 * Polls the current processing status of a recording.
 */
export async function getRecordingStatus(recordingId) {
  const res = await fetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}/status`);
  if (!res.ok) {
    throw new Error(`Failed to fetch status for recording ${recordingId}`);
  }
  return await res.json();
}

/**
 * Fetches timestamped transcript chunks for a ready recording.
 */
export async function getRecordingTranscript(recordingId) {
  const res = await fetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}/transcript`);
  if (!res.ok) {
    throw new Error(`Failed to fetch transcript for recording ${recordingId}`);
  }
  return await res.json();
}

/**
 * Deletes a recording, its metadata, media files, and vector chunks.
 */
export async function deleteRecording(recordingId) {
  const res = await fetch(`${API_BASE_URL}/media/${encodeURIComponent(recordingId)}`, {
    method: 'DELETE',
  });

  if (!res.ok) {
    let errDetail = 'Failed to delete recording';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Returns the direct media streaming URL for audio/video playback with HTTP Range support.
 */
export function getMediaStreamUrl(recordingId) {
  return `${API_BASE_URL}/media/stream/${encodeURIComponent(recordingId)}`;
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
    res = await fetch(`${API_BASE_URL}/api/rag/ask`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
  } catch (netErr) {
    console.error('RAG query fetch failed:', netErr);
    throw new Error('Connection failed while running the RAG query. Please ensure the backend server is running.');
  }

  if (!res.ok) {
    let errDetail = 'Failed to generate answer';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Fetches persistent chronological Q&A history for a recording.
 */
export async function getRAGHistory(recordingId, limit = 100, offset = 0) {
  let res;
  try {
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
    });
    res = await fetch(
      `${API_BASE_URL}/api/rag/history/${encodeURIComponent(recordingId)}?${params.toString()}`
    );
  } catch (netErr) {
    console.error('Failed to fetch RAG history:', netErr);
    throw new Error('Could not load saved Q&A history. Please check that the backend is running.');
  }

  if (!res.ok) {
    let errDetail = 'Failed to load Q&A history';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Deletes a single persisted Q&A history entry by ID.
 */
export async function deleteRAGHistoryItem(historyId) {
  const res = await fetch(`${API_BASE_URL}/api/rag/history/${encodeURIComponent(historyId)}`, {
    method: 'DELETE',
  });

  if (!res.ok) {
    let errDetail = 'Failed to delete Q&A history entry';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}

/**
 * Clears all persisted Q&A history for a recording without removing its transcript or vectors.
 */
export async function clearRecordingRAGHistory(recordingId) {
  const res = await fetch(
    `${API_BASE_URL}/api/rag/history/recording/${encodeURIComponent(recordingId)}`,
    { method: 'DELETE' }
  );

  if (!res.ok) {
    let errDetail = 'Failed to clear Q&A history';
    try {
      const errJson = await res.json();
      errDetail = errJson.detail || errDetail;
    } catch (_) {}
    throw new Error(errDetail);
  }

  return await res.json();
}
