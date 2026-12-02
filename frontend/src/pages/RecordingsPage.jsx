import React, { useState, useMemo } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Upload,
  Search,
  Filter,
  ArrowUpDown,
  LayoutGrid,
  List as ListIcon,
  FileAudio,
  Trash2,
  Play,
  Film,
  Mic,
  Clock,
  AlertTriangle
} from 'lucide-react';
import RecordingCard, { StatusBadge } from '../components/RecordingCard';
import EmptyState from '../components/EmptyState';

function formatDuration(seconds) {
  if (!seconds || seconds <= 0) return '—';
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatDate(val) {
  if (!val) return '—';
  const ms = typeof val === 'number' ? (val < 1e11 ? val * 1000 : val) : Date.parse(val);
  if (isNaN(ms)) return '—';
  const d = new Date(ms);
  return d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' });
}

export default function RecordingsPage({
  recordings,
  activeRecordingId,
  onSelectRecording,
  onDeleteRecording,
  onRetryRecording,
  onOpenUpload
}) {
  const navigate = useNavigate();
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('all');
  const [typeFilter, setTypeFilter] = useState('all');
  const [sortBy, setSortBy] = useState('newest');
  const [viewMode, setViewMode] = useState('grid'); // 'grid' | 'list'

  // Filter & sort recordings
  const filteredRecordings = useMemo(() => {
    return recordings.filter(rec => {
      // Query search
      if (searchQuery.trim()) {
        const q = searchQuery.toLowerCase();
        const matchesName = rec.original_filename?.toLowerCase().includes(q);
        const matchesId = rec.recording_id?.toLowerCase().includes(q);
        if (!matchesName && !matchesId) return false;
      }
      // Status filter
      if (statusFilter !== 'all' && rec.status !== statusFilter) {
        return false;
      }
      // Type filter
      if (typeFilter !== 'all' && rec.media_type !== typeFilter) {
        return false;
      }
      return true;
    }).sort((a, b) => {
      const getMs = (v) => (typeof v === 'number' ? (v < 1e11 ? v * 1000 : v) : (new Date(v || 0).getTime() || 0));
      if (sortBy === 'newest') {
        return getMs(b.created_at) - getMs(a.created_at);
      }
      if (sortBy === 'oldest') {
        return getMs(a.created_at) - getMs(b.created_at);
      }
      if (sortBy === 'name') {
        return (a.original_filename || '').localeCompare(b.original_filename || '');
      }
      if (sortBy === 'duration') {
        return (b.duration_seconds || 0) - (a.duration_seconds || 0);
      }
      return 0;
    });
  }, [recordings, searchQuery, statusFilter, typeFilter, sortBy]);

  const handleOpen = (recording) => {
    onSelectRecording(recording);
    navigate(`/recordings/${recording.recording_id}`);
  };

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
      {/* Controls Bar: Search, Filters, Sorting, View Toggle */}
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        <div style={{ display: 'flex', gap: 'var(--space-3)', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between' }}>
          {/* Search Bar */}
          <div style={{ position: 'relative', flex: '1', minWidth: 260, maxWidth: 440 }}>
            <Search size={15} style={{ position: 'absolute', left: 12, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-muted)' }} />
            <input
              type="text"
              className="input"
              style={{ paddingLeft: 36 }}
              placeholder="Search recordings by name…"
              value={searchQuery}
              onChange={e => setSearchQuery(e.target.value)}
              aria-label="Search recordings"
            />
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
            {/* Status Filter */}
            <select
              className="input"
              style={{ width: 'auto', padding: '6px 12px', fontSize: 'var(--text-xs)' }}
              value={statusFilter}
              onChange={e => setStatusFilter(e.target.value)}
              aria-label="Filter by status"
            >
              <option value="all">All Statuses</option>
              <option value="ready">Ready</option>
              <option value="processing">Processing</option>
              <option value="failed">Failed</option>
            </select>

            {/* Media Type Filter */}
            <select
              className="input"
              style={{ width: 'auto', padding: '6px 12px', fontSize: 'var(--text-xs)' }}
              value={typeFilter}
              onChange={e => setTypeFilter(e.target.value)}
              aria-label="Filter by media type"
            >
              <option value="all">All Media</option>
              <option value="audio">Audio Only</option>
              <option value="video">Video Only</option>
            </select>

            {/* Sort Dropdown */}
            <select
              className="input"
              style={{ width: 'auto', padding: '6px 12px', fontSize: 'var(--text-xs)' }}
              value={sortBy}
              onChange={e => setSortBy(e.target.value)}
              aria-label="Sort recordings"
            >
              <option value="newest">Newest First</option>
              <option value="oldest">Oldest First</option>
              <option value="name">Name (A-Z)</option>
              <option value="duration">Longest Duration</option>
            </select>

            {/* View Mode Toggle */}
            <div style={{ display: 'flex', background: 'var(--color-bg-input)', border: '1px solid var(--color-border-default)', borderRadius: 'var(--radius-md)', padding: 2 }}>
              <button
                className={`btn btn-ghost btn-icon btn-sm ${viewMode === 'grid' ? 'active' : ''}`}
                style={viewMode === 'grid' ? { background: 'var(--color-bg-overlay)', color: 'var(--color-text-primary)' } : {}}
                onClick={() => setViewMode('grid')}
                title="Grid view"
                aria-label="Grid view"
              >
                <LayoutGrid size={14} />
              </button>
              <button
                className={`btn btn-ghost btn-icon btn-sm ${viewMode === 'list' ? 'active' : ''}`}
                style={viewMode === 'list' ? { background: 'var(--color-bg-overlay)', color: 'var(--color-text-primary)' } : {}}
                onClick={() => setViewMode('list')}
                title="List view"
                aria-label="List view"
              >
                <ListIcon size={14} />
              </button>
            </div>

            {/* Upload Button */}
            <button className="btn btn-primary" onClick={onOpenUpload} title="Upload a file or add a link">
              <Upload size={14} /> Add Recording
            </button>
          </div>
        </div>

        {/* Count summary */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
          <span>Showing {filteredRecordings.length} of {recordings.length} recording(s)</span>
          {(searchQuery || statusFilter !== 'all' || typeFilter !== 'all') && (
            <button
              className="btn btn-ghost btn-sm"
              style={{ fontSize: 'var(--text-xs)', padding: '2px 8px' }}
              onClick={() => {
                setSearchQuery('');
                setStatusFilter('all');
                setTypeFilter('all');
              }}
            >
              Reset filters
            </button>
          )}
        </div>
      </div>

      {/* Main Content Area */}
      {recordings.length === 0 ? (
        <EmptyState
          icon={<FileAudio size={28} />}
          title="No recordings yet"
          description="Upload an audio or video recording to process and search."
        >
          <button className="btn btn-primary" onClick={onOpenUpload}>
            <Upload size={14} /> Add Recording
          </button>
        </EmptyState>
      ) : filteredRecordings.length === 0 ? (
        <EmptyState
          icon={<Search size={28} />}
          title="No recordings found"
          description="No recordings match your current filters or search term."
        >
          <button className="btn btn-secondary btn-sm" onClick={() => { setSearchQuery(''); setStatusFilter('all'); setTypeFilter('all'); }}>
            Clear Filters
          </button>
        </EmptyState>
      ) : viewMode === 'grid' ? (
        <div className="recordings-grid">
          {filteredRecordings.map(recording => (
            <RecordingCard
              key={recording.recording_id}
              recording={recording}
              isActive={recording.recording_id === activeRecordingId}
              onSelect={handleOpen}
              onDelete={onDeleteRecording}
              onRetry={onRetryRecording}
            />
          ))}
        </div>
      ) : (
        /* List View */
        <div className="card" style={{ padding: 0, overflow: 'hidden' }}>
          <div style={{
            display: 'grid',
            gridTemplateColumns: 'minmax(200px, 2fr) 110px 100px 110px 100px',
            padding: '10px 16px',
            background: 'var(--color-bg-elevated)',
            borderBottom: '1px solid var(--color-border-subtle)',
            fontSize: 'var(--text-xs)',
            fontWeight: 'var(--weight-semibold)',
            color: 'var(--color-text-muted)',
            textTransform: 'uppercase',
            letterSpacing: '0.05em'
          }}>
            <span>Recording</span>
            <span>Status</span>
            <span>Duration</span>
            <span>Date</span>
            <span style={{ textAlign: 'right' }}>Actions</span>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column' }}>
            {filteredRecordings.map((recording, idx) => {
              const isVideo = recording.media_type === 'video';
              return (
                <div
                  key={recording.recording_id}
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'minmax(200px, 2fr) 110px 100px 110px 100px',
                    padding: '12px 16px',
                    alignItems: 'center',
                    borderBottom: idx === filteredRecordings.length - 1 ? 'none' : '1px solid var(--color-border-subtle)',
                    background: recording.recording_id === activeRecordingId ? 'var(--color-accent-subtle)' : 'transparent',
                    cursor: 'pointer',
                    transition: 'background var(--transition-base)'
                  }}
                  onClick={() => handleOpen(recording)}
                  className="card-hover"
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', minWidth: 0 }}>
                    <div style={{
                      width: 28,
                      height: 28,
                      borderRadius: 'var(--radius-md)',
                      background: 'var(--color-bg-overlay)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      color: 'var(--color-text-secondary)',
                      flexShrink: 0
                    }}>
                      {isVideo ? <Film size={14} /> : <Mic size={14} />}
                    </div>
                    <div style={{ minWidth: 0 }}>
                      <p className="truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>
                        {recording.original_filename}
                      </p>
                      {recording.error_message && recording.status === 'failed' && (
                        <p className="truncate" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-danger)' }}>
                          {recording.error_message}
                        </p>
                      )}
                    </div>
                  </div>

                  <div>
                    <StatusBadge status={recording.status} />
                  </div>

                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                    {formatDuration(recording.duration_seconds)}
                  </span>

                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                    {formatDate(recording.created_at)}
                  </span>

                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 'var(--space-1)' }}>
                    {recording.status === 'ready' && (
                      <button
                        className="btn btn-ghost btn-icon btn-sm"
                        onClick={(e) => { e.stopPropagation(); handleOpen(recording); }}
                        title="Open recording"
                        aria-label="Open recording"
                      >
                        <Play size={14} />
                      </button>
                    )}
                    <button
                      className="btn btn-ghost btn-icon btn-sm"
                      style={{ color: 'var(--color-text-muted)' }}
                      onClick={(e) => { e.stopPropagation(); onDeleteRecording(recording.recording_id); }}
                      title="Delete recording"
                      aria-label="Delete recording"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
