import React, { useState, useEffect, useCallback } from 'react';
import { Routes, Route, useNavigate, useLocation, Navigate } from 'react-router-dom';
import AppSidebar from './components/AppSidebar';
import AppHeader from './components/AppHeader';
import DashboardPage from './pages/DashboardPage';
import RecordingsPage from './pages/RecordingsPage';
import RecordingWorkspacePage from './pages/RecordingWorkspacePage';
import SearchPage from './pages/SearchPage';
import SettingsPage from './pages/SettingsPage';
import UploadDialog from './components/UploadDialog';
import ConfirmDialog from './components/ConfirmDialog';
import { ToastProvider, useToast } from './contexts/ToastContext';
import {
  checkBackendHealth,
  listRecordings,
  deleteRecording,
  retryRecording
} from './api';
import { Upload } from 'lucide-react';

function AppContent() {
  const navigate = useNavigate();
  const location = useLocation();
  const { addToast } = useToast();

  const [isBackendOnline, setIsBackendOnline] = useState(false);
  const [recordings, setRecordings] = useState([]);
  const [activeRecordingId, setActiveRecordingId] = useState(null);
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [sidebarOpen, setSidebarOpen] = useState(false);

  // Deletion modal state
  const [deleteTargetId, setDeleteTargetId] = useState(null);
  const [isDeleting, setIsDeleting] = useState(false);

  // Fetch recordings & health
  const refreshRecordings = useCallback(async () => {
    try {
      const isOnline = await checkBackendHealth();
      setIsBackendOnline(isOnline);
      if (isOnline) {
        const recList = await listRecordings();
        setRecordings(recList);
      }
    } catch (err) {
      console.error('Failed to refresh recordings:', err);
    }
  }, []);

  useEffect(() => {
    refreshRecordings();
    const interval = setInterval(refreshRecordings, 15000);
    return () => clearInterval(interval);
  }, [refreshRecordings]);

  // Handle successful upload
  const handleUploadSuccess = async (newRecordingId) => {
    await refreshRecordings();
    setActiveRecordingId(newRecordingId);
    navigate(`/recordings/${newRecordingId}`);
  };

  // Open confirmation modal for deletion
  const requestDeleteRecording = (recordingId) => {
    const target = recordings.find(r => r.recording_id === recordingId);
    if (target?.status === 'processing') {
      addToast('Cannot delete a recording while it is actively processing.', 'warning');
      return;
    }
    setDeleteTargetId(recordingId);
  };

  // Confirm and execute deletion
  const handleConfirmDelete = async () => {
    if (!deleteTargetId) return;
    setIsDeleting(true);
    try {
      await deleteRecording(deleteTargetId);
      addToast('Recording successfully deleted.', 'success');
      setRecordings(prev => prev.filter(r => r.recording_id !== deleteTargetId));
      if (activeRecordingId === deleteTargetId) {
        setActiveRecordingId(null);
        navigate('/recordings');
      }
    } catch (err) {
      addToast(err.message || 'Failed to delete recording', 'error');
    } finally {
      setIsDeleting(false);
      setDeleteTargetId(null);
    }
  };

  const handleUpdateRecording = (updated) => {
    setRecordings(prev => prev.map(r => r.recording_id === updated.recording_id ? updated : r));
  };

  const handleRetryRecording = async (recordingId) => {
    try {
      await retryRecording(recordingId);
      addToast('Retrying URL ingestion…', 'info');
      await refreshRecordings();
    } catch (err) {
      addToast(err.message || 'Failed to retry recording', 'error');
    }
  };

  // Compute header title based on location
  const getHeaderTitle = () => {
    const path = location.pathname;
    if (path === '/') return 'Overview';
    if (path === '/recordings') return 'My Recordings';
    if (path.startsWith('/recordings/')) return 'Recording Workspace';
    if (path === '/search') return 'Search & Evidence Retrieval';
    if (path === '/settings') return 'Settings & Architecture';
    return 'EchoTrace';
  };

  const targetRecordingForDelete = recordings.find(r => r.recording_id === deleteTargetId);

  return (
    <div className="app-shell">
      {/* Sidebar Navigation */}
      <AppSidebar
        isBackendOnline={isBackendOnline}
        recordingsCount={recordings.length}
        sidebarOpen={sidebarOpen}
        setSidebarOpen={setSidebarOpen}
      />

      {/* Main Content Area */}
      <div className="app-main">
        <AppHeader
          title={getHeaderTitle()}
          onMenuClick={() => setSidebarOpen(true)}
          actions={
            <button className="btn btn-primary btn-sm" onClick={() => setIsUploadOpen(true)}>
              <Upload size={14} /> Upload Media
            </button>
          }
        />

        <Routes>
          <Route
            path="/"
            element={
              <DashboardPage
                recordings={recordings}
                onOpenUpload={() => setIsUploadOpen(true)}
                onSelectRecording={(rec) => setActiveRecordingId(rec.recording_id)}
                onDeleteRecording={requestDeleteRecording}
                onRetryRecording={handleRetryRecording}
              />
            }
          />
          <Route
            path="/recordings"
            element={
              <RecordingsPage
                recordings={recordings}
                activeRecordingId={activeRecordingId}
                onSelectRecording={(rec) => setActiveRecordingId(rec.recording_id)}
                onDeleteRecording={requestDeleteRecording}
                onRetryRecording={handleRetryRecording}
                onOpenUpload={() => setIsUploadOpen(true)}
              />
            }
          />
          <Route
            path="/recordings/:id"
            element={
              <RecordingWorkspacePage
                recordings={recordings}
                onDeleteRecording={requestDeleteRecording}
                onRetryRecording={handleRetryRecording}
                onUpdateRecording={handleUpdateRecording}
              />
            }
          />
          <Route
            path="/search"
            element={
              <SearchPage
                recordings={recordings}
              />
            }
          />
          <Route
            path="/settings"
            element={
              <SettingsPage
                isBackendOnline={isBackendOnline}
                onRefreshHealth={setIsBackendOnline}
              />
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>

      {/* Upload Dialog Modal */}
      <UploadDialog
        open={isUploadOpen}
        onClose={() => setIsUploadOpen(false)}
        onUploadSuccess={handleUploadSuccess}
      />

      {/* Deletion Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(deleteTargetId)}
        title="Delete Recording"
        message={`Are you sure you want to delete "${targetRecordingForDelete?.original_filename || 'this recording'}"? This will permanently delete the audio/video file, metadata, and all indexed vector chunks from ChromaDB.`}
        confirmLabel={isDeleting ? 'Deleting…' : 'Delete Recording'}
        confirmVariant="btn-danger"
        onConfirm={handleConfirmDelete}
        onCancel={() => { if (!isDeleting) setDeleteTargetId(null); }}
      />
    </div>
  );
}

export default function App() {
  return (
    <ToastProvider>
      <AppContent />
    </ToastProvider>
  );
}
