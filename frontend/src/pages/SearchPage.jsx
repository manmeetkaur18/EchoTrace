import React, { useState, useEffect, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Search,
  Sparkles,
  Info,
  Layers,
  ArrowRight,
  FileAudio,
  FileText,
  Film,
  Mic,
  ChevronRight,
  ExternalLink,
  Clock,
  Loader2,
  AlertTriangle,
} from 'lucide-react';
import AIChatPanel from '../components/AIChatPanel';
import EmptyState from '../components/EmptyState';
import { searchTranscriptSections } from '../api';

export default function SearchPage({ recordings }) {
  const navigate = useNavigate();
  const readyRecordings = useMemo(
    () => recordings.filter(r => r.status === 'ready'),
    [recordings]
  );

  const [selectedRecordingId, setSelectedRecordingId] = useState(() => {
    return readyRecordings.length > 0 ? readyRecordings[0].recording_id : '';
  });
  const [searchPhrase, setSearchPhrase] = useState('');
  const [searchAllRecordings, setSearchAllRecordings] = useState(true);
  const [isSearching, setIsSearching] = useState(false);
  const [searchError, setSearchError] = useState('');
  const [searchResults, setSearchResults] = useState(null);

  // Sync selection once recordings finish loading or if the selected recording is deleted
  useEffect(() => {
    if (readyRecordings.length === 0) {
      if (selectedRecordingId !== '') setSelectedRecordingId('');
      return;
    }
    const stillExists = readyRecordings.some(r => r.recording_id === selectedRecordingId);
    if (!selectedRecordingId || !stillExists) {
      setSelectedRecordingId(readyRecordings[0].recording_id);
    }
  }, [readyRecordings, selectedRecordingId]);

  const selectedRecording = readyRecordings.find(r => r.recording_id === selectedRecordingId);

  const handleSeekFromSearch = (seconds) => {
    if (selectedRecordingId) {
      const ts = typeof seconds === 'number' && !isNaN(seconds) ? `?t=${Math.max(0, seconds)}` : '';
      navigate(`/recordings/${selectedRecordingId}${ts}`);
    }
  };

  const handlePhraseSearch = async (e) => {
    e?.preventDefault();
    const cleaned = searchPhrase.trim();
    if (!cleaned || isSearching) return;
    setIsSearching(true);
    setSearchError('');
    try {
      const targetId = searchAllRecordings ? null : (selectedRecordingId || null);
      const data = await searchTranscriptSections(cleaned, targetId, 12);
      setSearchResults(data.results || []);
    } catch (err) {
      setSearchError(err?.message || 'Failed to search transcripts.');
    } finally {
      setIsSearching(false);
    }
  };

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      {/* Search Scope Notice Banner */}
      <div className="alert alert-info">
        <Info size={16} style={{ flexShrink: 0, marginTop: 2 }} />
        <div className="alert-body">
          <p className="alert-title">Search &amp; Ask Inside Recordings</p>
          <p className="alert-message">
            Search exact phrases across ready transcripts or ask questions backed by quotes and clickable timestamps.
          </p>
        </div>
      </div>

      {readyRecordings.length === 0 ? (
        <EmptyState
          icon={<Search size={28} />}
          title="No ready recordings to search yet"
          description={
            recordings.some((r) => r.status === 'waiting_for_transcript' || r.status === 'failed')
              ? 'You have URL recordings awaiting a transcript in My Recordings. Open a recording and click Import Transcript Instead (.srt, .vtt, or pasted text) to unlock Search & Ask AI.'
              : 'Add a recording or import a transcript first. Once processing completes, you can search phrases and ask AI here.'
          }
        >
          <button className="btn btn-primary" onClick={() => navigate('/recordings')}>
            Go to Recordings
          </button>
        </EmptyState>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          {/* Direct Transcript Phrase & Semantic Search */}
          <form className="card card-sm" onSubmit={handlePhraseSearch} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
              <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Search size={14} color="var(--color-accent-fg)" /> Search Transcript Phrases
              </span>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', cursor: 'pointer' }}>
                <input
                  type="checkbox"
                  checked={searchAllRecordings}
                  onChange={e => setSearchAllRecordings(e.target.checked)}
                />
                Search all ready recordings
              </label>
            </div>
            <div className="url-input-group">
              <input
                type="search"
                className="input"
                placeholder="Search any spoken phrase, topic, or keyword…"
                value={searchPhrase}
                onChange={e => setSearchPhrase(e.target.value)}
                aria-label="Search transcript phrases"
                disabled={isSearching}
              />
              <button
                type="submit"
                className="btn btn-primary"
                disabled={isSearching || !searchPhrase.trim()}
              >
                {isSearching
                  ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Searching…</>
                  : <><Search size={14} /> Search</>}
              </button>
            </div>

            {searchError && (
              <div className="alert alert-danger">
                <AlertTriangle size={14} style={{ flexShrink: 0, marginTop: 2 }} />
                <p className="alert-message">{searchError}</p>
              </div>
            )}

            {Array.isArray(searchResults) && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                  {searchResults.length === 0
                    ? `No matching sections found for "${searchPhrase.trim()}".`
                    : `${searchResults.length} matching transcript section${searchResults.length === 1 ? '' : 's'}`}
                </p>
                {searchResults.map((item) => (
                  <button
                    key={item.chunk_id}
                    type="button"
                    onClick={() => navigate(`/recordings/${item.recording_id}?t=${Math.max(0, item.start || 0)}`)}
                    style={{
                      textAlign: 'left',
                      padding: 'var(--space-3)',
                      borderRadius: 'var(--radius-md)',
                      background: 'var(--color-bg-elevated)',
                      border: '1px solid var(--color-border-subtle)',
                      cursor: 'pointer',
                      display: 'flex',
                      flexDirection: 'column',
                      gap: 4,
                    }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                      <span className="truncate" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)', maxWidth: '100%' }}>
                        {item.recording_title || item.recording_id}
                      </span>
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-xs)', color: 'var(--color-accent-fg)' }}>
                        <span className="badge badge-default" style={{ fontSize: 10 }}>
                          {item.match_type === 'phrase' ? 'Exact phrase' : 'Semantic'}
                        </span>
                        <Clock size={11} /> {item.timestamp_range}
                      </span>
                    </div>
                    <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 1.45 }}>
                      {item.text}
                    </p>
                  </button>
                ))}
              </div>
            )}
          </form>

          {/* Target Recording Selector */}
          <div className="card card-sm" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-3)' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', minWidth: 0, flex: '1 1 220px', maxWidth: '100%' }}>
              <div style={{
                width: 34,
                height: 34,
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-accent-subtle)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: 'var(--color-accent-fg)',
                flexShrink: 0
              }}>
                {selectedRecording?.media_type === 'transcript'
                  ? <FileText size={16} />
                  : selectedRecording?.media_type === 'video'
                    ? <Film size={16} />
                    : <Mic size={16} />}
              </div>
              <div style={{ minWidth: 0, flex: 1 }}>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
                  Recording
                </p>
                <select
                  className="input"
                  style={{
                    padding: '6px 8px',
                    fontSize: 'var(--text-sm)',
                    fontWeight: 'var(--weight-medium)',
                    marginTop: 2,
                    background: 'var(--color-bg-overlay)',
                    width: '100%',
                    maxWidth: '100%',
                    textOverflow: 'ellipsis',
                  }}
                  value={selectedRecordingId}
                  onChange={e => setSelectedRecordingId(e.target.value)}
                  aria-label="Select recording for search"
                >
                  {readyRecordings.map(r => (
                    <option key={r.recording_id} value={r.recording_id}>
                      {r.original_filename} ({r.chunk_count || 0} sections)
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {selectedRecording && (
              <button
                className="btn btn-secondary btn-sm"
                onClick={() => navigate(`/recordings/${selectedRecording.recording_id}`)}
              >
                Open in Workspace <ExternalLink size={12} />
              </button>
            )}
          </div>

          {/* AI Search & Q&A Panel */}
          <div className="search-rag-container">
            <AIChatPanel
              activeRecordingId={selectedRecordingId}
              onSeek={handleSeekFromSearch}
            />
          </div>
        </div>
      )}
    </div>
  );
}
