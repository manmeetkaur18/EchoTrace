import React, { useState, useEffect, useCallback } from 'react';
import { Routes, Route, useNavigate, useLocation, Navigate } from 'react-router-dom';
import AppSidebar from './components/AppSidebar';
import AppHeader from './components/AppHeader';
import DashboardPage from './pages/DashboardPage';
import FeaturesPage from './pages/FeaturesPage';
import AuthPage from './pages/AuthPage';
import ForgotPasswordPage from './pages/ForgotPasswordPage';
import ResetPasswordPage from './pages/ResetPasswordPage';
import RecordingsPage from './pages/RecordingsPage';
import RecordingWorkspacePage from './pages/RecordingWorkspacePage';
import SearchPage from './pages/SearchPage';
import StudyModePage from './pages/StudyModePage';
import SettingsPage from './pages/SettingsPage';

const DiagnosticsPage = import.meta.env.DEV
  ? React.lazy(() => import('./pages/DiagnosticsPage'))
  : null;
import UploadDialog from './components/UploadDialog';
import AuthDialog from './components/AuthDialog';
import ConfirmDialog from './components/ConfirmDialog';
import PrivateRouteGate from './components/PrivateRouteGate';
import { ToastProvider, useToast } from './contexts/ToastContext';
import { applyThemePreference, subscribeSystemThemeChange } from './utils/preferences';
import {
  checkBackendHealth,
  fetchPublicOverview,
  fetchCurrentUser,
  logoutAccount,
  listRecordings,
  deleteRecording,
  retryRecording,
} from './api';
import { Upload, LogIn, UserPlus, LogOut, User, Loader2 } from 'lucide-react';

function AppContent() {
  const navigate = useNavigate();
  const location = useLocation();
  const { addToast } = useToast();

  const [isBackendOnline, setIsBackendOnline] = useState(false);
  const [user, setUser] = useState(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [publicOverview, setPublicOverview] = useState(null);

  const [recordings, setRecordings] = useState([]);
  const [activeRecordingId, setActiveRecordingId] = useState(null);
  const [isUploadOpen, setIsUploadOpen] = useState(false);
  const [uploadInitialTab, setUploadInitialTab] = useState('file');
  const [uploadDraft, setUploadDraft] = useState(null);
  const [sidebarOpen, setSidebarOpen] = useState(false);

  // Auth modal state (triggered when unauthenticated visitors click Upload / private actions)
  const [authDialog, setAuthDialog] = useState({
    open: false,
    mode: 'login',
    promptMessage: 'Sign in to add and search your own recordings.',
    pendingUploadTab: null,
  });

  // Deletion modal state
  const [deleteTargetId, setDeleteTargetId] = useState(null);
  const [isDeleting, setIsDeleting] = useState(false);

  const refreshRecordings = useCallback(async (authedUser) => {
    const activeUser = authedUser !== undefined ? authedUser : user;
    try {
      const isOnline = await checkBackendHealth();
      setIsBackendOnline(isOnline);
      if (isOnline && activeUser) {
        const recList = await listRecordings();
        setRecordings(recList);
      } else {
        setRecordings([]);
      }
    } catch (err) {
      if (err?.status === 401) {
        setUser(null);
        setRecordings([]);
      } else {
        console.error('Failed to refresh recordings:', err);
      }
    }
  }, [user]);

  // Initial boot: load public overview + check session (without redirecting public visitors!)
  useEffect(() => {
    let mounted = true;
    const init = async () => {
      try {
        const [online, overview, currentUser] = await Promise.all([
          checkBackendHealth(),
          fetchPublicOverview().catch(() => null),
          fetchCurrentUser().catch(() => null),
        ]);
        if (!mounted) return;
        setIsBackendOnline(online);
        if (overview) setPublicOverview(overview);
        setUser(currentUser);
        if (online && currentUser) {
          const recList = await listRecordings().catch(() => []);
          if (mounted) setRecordings(recList);
        }
      } finally {
        if (mounted) setAuthLoading(false);
      }
    };
    init();
    return () => {
      mounted = false;
    };
  }, []);

  // Periodic background refresh when logged in (poll faster while any job is active)
  const hasProcessingRecording = recordings.some((r) => r.status === 'processing' || r.status === 'uploaded');
  useEffect(() => {
    if (!user) return;
    const pollMs = hasProcessingRecording ? 4000 : 15000;
    const interval = setInterval(() => refreshRecordings(user), pollMs);
    return () => clearInterval(interval);
  }, [user, hasProcessingRecording, refreshRecordings]);

  // Keep system theme synced when user selects 'system' appearance
  useEffect(() => {
    applyThemePreference();
    return subscribeSystemThemeChange();
  }, []);

  // Gate upload actions behind auth
  const handleRequestUpload = useCallback((preferredTab = 'file', draft = null) => {
    const cleanTab = preferredTab === 'url' || preferredTab === 'transcript' ? preferredTab : 'file';
    if (!user) {
      setAuthDialog({
        open: true,
        mode: 'login',
        promptMessage:
          cleanTab === 'url'
            ? 'Sign in to import a recording from a supported link.'
            : cleanTab === 'transcript'
              ? 'Sign in to import a transcript into your private workspace.'
              : 'Sign in to upload your audio or video files.',
        pendingUploadTab: cleanTab,
      });
      return;
    }
    setUploadDraft(draft);
    setUploadInitialTab(cleanTab);
    setIsUploadOpen(true);
  }, [user]);

  const handleAuthSuccess = useCallback(
    async (authedUser, pendingUpload = false) => {
      setUser(authedUser);
      setAuthDialog((prev) => ({ ...prev, open: false, pendingUploadTab: null }));
      await refreshRecordings(authedUser);
      addToast(`Signed in as ${authedUser.name}`, 'success');
      if (pendingUpload === 'file' || pendingUpload === 'url') {
        setUploadInitialTab(pendingUpload);
        setIsUploadOpen(true);
      } else if (pendingUpload === true) {
        setUploadInitialTab('file');
        setIsUploadOpen(true);
      }
    },
    [refreshRecordings, addToast]
  );

  const handleLogout = useCallback(async () => {
    await logoutAccount();
    setUser(null);
    setRecordings([]);
    setActiveRecordingId(null);
    setIsUploadOpen(false);
    addToast('Logged out successfully.', 'info');
    navigate('/');
  }, [addToast, navigate]);

  const handleUploadSuccess = async (newRecordingId) => {
    await refreshRecordings(user);
    setActiveRecordingId(newRecordingId);
    navigate(`/recordings/${newRecordingId}`);
  };

  const requestDeleteRecording = (recordingId) => {
    if (!user) {
      setAuthDialog({
        open: true,
        mode: 'login',
        promptMessage: 'Sign in to manage your recordings.',
        pendingUpload: false,
      });
      return;
    }
    const target = recordings.find((r) => r.recording_id === recordingId);
    if (target?.status === 'processing') {
      addToast('Cannot delete a recording while it is actively processing.', 'warning');
      return;
    }
    setDeleteTargetId(recordingId);
  };

  const handleConfirmDelete = async () => {
    if (!deleteTargetId) return;
    setIsDeleting(true);
    try {
      await deleteRecording(deleteTargetId);
      addToast('Recording successfully deleted.', 'success');
      setRecordings((prev) => prev.filter((r) => r.recording_id !== deleteTargetId));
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
    setRecordings((prev) =>
      prev.map((r) => (r.recording_id === updated.recording_id ? updated : r))
    );
  };

  const handleRetryRecording = async (recordingId) => {
    try {
      await retryRecording(recordingId);
      addToast('Retrying link import…', 'info');
      await refreshRecordings(user);
    } catch (err) {
      addToast(err.message || 'Failed to retry recording', 'error');
    }
  };

  const getHeaderTitle = () => {
    const path = location.pathname;
    if (path === '/') return 'Dashboard';
    if (path === '/features') return 'Features';
    if (path === '/login') return 'Login';
    if (path === '/signup') return 'Sign Up';
    if (path === '/forgot-password') return 'Forgot Password';
    if (path === '/reset-password') return 'Reset Password';
    if (path === '/recordings') return 'My Recordings';
    if (path.startsWith('/recordings/')) return 'Recording Workspace';
    if (path === '/search') return 'Search & Q&A';
    if (path === '/study') return 'Study Mode';
    if (path === '/settings') return 'Settings';
    if (path === '/diagnostics') return 'System Diagnostics';
    return 'EchoTrace';
  };

  const renderPrivateElement = (element) => {
    if (authLoading) {
      return (
        <div className="page-content" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: 280 }}>
          <Loader2 size={24} style={{ animation: 'spin 1s linear infinite', color: 'var(--color-accent)' }} />
        </div>
      );
    }
    if (!user) {
      return (
        <PrivateRouteGate
          onOpenLogin={() =>
            setAuthDialog({
              open: true,
              mode: 'login',
              promptMessage: 'Sign in to access your personal recordings, transcripts, and Q&A history.',
              pendingUpload: false,
            })
          }
          onOpenSignup={() =>
            setAuthDialog({
              open: true,
              mode: 'signup',
              promptMessage: 'Create an account to upload and analyze your videos.',
              pendingUpload: false,
            })
          }
        />
      );
    }
    return element;
  };

  const targetRecordingForDelete = recordings.find((r) => r.recording_id === deleteTargetId);

  return (
    <div className="app-shell">
      <AppSidebar
        user={user}
        isBackendOnline={isBackendOnline}
        recordingsCount={recordings.length}
        sidebarOpen={sidebarOpen}
        setSidebarOpen={setSidebarOpen}
        onRequestUpload={handleRequestUpload}
        onLogout={handleLogout}
      />

      <div className="app-main">
        <AppHeader
          title={getHeaderTitle()}
          onMenuClick={() => setSidebarOpen(true)}
          actions={
            user ? (
              <div className="header-actions-row">
                <span
                  className="badge header-user-badge"
                  title={user.email}
                >
                  <User size={12} style={{ flexShrink: 0 }} />
                  <span className="truncate">{user.name}</span>
                </span>
                <button className="btn btn-primary btn-sm" onClick={() => handleRequestUpload('file')} title="Upload an audio or video file or add a link">
                  <Upload size={14} />
                  <span className="header-upload-full">Add Recording</span>
                  <span className="header-upload-short">Add</span>
                </button>
                <button className="btn btn-ghost btn-sm" onClick={handleLogout} aria-label="Sign out" title="Sign out of EchoTrace">
                  <LogOut size={14} />
                  <span className="header-signout-label">Sign Out</span>
                </button>
              </div>
            ) : (
              <div className="header-actions-row">
                <button className="btn btn-ghost btn-sm" onClick={() => navigate('/login')}>
                  <LogIn size={14} /> Login
                </button>
                <button className="btn btn-secondary btn-sm" onClick={() => navigate('/signup')}>
                  <UserPlus size={14} /> Sign Up
                </button>
                <button className="btn btn-primary btn-sm header-btn-upload-optional" onClick={() => handleRequestUpload('file')} title="Sign in to add your first recording">
                  <Upload size={14} /> Add Recording
                </button>
              </div>
            )
          }
        />

        <Routes>
          <Route
            path="/"
            element={
              <DashboardPage
                user={user}
                publicOverview={publicOverview}
                recordings={recordings}
                onOpenUpload={handleRequestUpload}
                onOpenLogin={() => navigate('/login')}
                onOpenSignup={() => navigate('/signup')}
                onSelectRecording={(rec) => setActiveRecordingId(rec.recording_id)}
                onDeleteRecording={requestDeleteRecording}
                onRetryRecording={handleRetryRecording}
              />
            }
          />
          <Route
            path="/features"
            element={
              <FeaturesPage
                publicOverview={publicOverview}
                user={user}
                onRequestUpload={handleRequestUpload}
              />
            }
          />
          <Route
            path="/login"
            element={
              <AuthPage
                mode="login"
                user={user}
                onAuthSuccess={(authedUser, pendingUpload) => handleAuthSuccess(authedUser, pendingUpload)}
              />
            }
          />
          <Route
            path="/signup"
            element={
              <AuthPage
                mode="signup"
                user={user}
                onAuthSuccess={(authedUser, pendingUpload) => handleAuthSuccess(authedUser, pendingUpload)}
              />
            }
          />
          <Route path="/forgot-password" element={<ForgotPasswordPage />} />
          <Route
            path="/reset-password"
            element={
              <ResetPasswordPage
                onPasswordReset={() => {
                  setUser(null);
                  setRecordings([]);
                  setActiveRecordingId(null);
                }}
              />
            }
          />
          <Route
            path="/recordings"
            element={renderPrivateElement(
              <RecordingsPage
                recordings={recordings}
                activeRecordingId={activeRecordingId}
                onSelectRecording={(rec) => setActiveRecordingId(rec.recording_id)}
                onDeleteRecording={requestDeleteRecording}
                onRetryRecording={handleRetryRecording}
                onOpenUpload={handleRequestUpload}
              />
            )}
          />
          <Route
            path="/recordings/:id"
            element={renderPrivateElement(
              <RecordingWorkspacePage
                recordings={recordings}
                onDeleteRecording={requestDeleteRecording}
                onRetryRecording={handleRetryRecording}
                onOpenTranscriptImport={(draft) => handleRequestUpload('transcript', draft)}
                onOpenFileUpload={() => handleRequestUpload('file')}
                onUpdateRecording={handleUpdateRecording}
              />
            )}
          />
          <Route
            path="/search"
            element={renderPrivateElement(<SearchPage recordings={recordings} />)}
          />
          <Route
            path="/study"
            element={renderPrivateElement(
              <StudyModePage
                recordings={recordings}
                onRefreshRecordings={() => refreshRecordings(user)}
              />
            )}
          />
          <Route
            path="/settings"
            element={renderPrivateElement(
              <SettingsPage
                user={user}
                recordings={recordings}
                onUserUpdate={setUser}
                onDeleteRecording={requestDeleteRecording}
                onLogout={handleLogout}
              />
            )}
          />
          <Route
            path="/diagnostics"
            element={
              import.meta.env.DEV && DiagnosticsPage ? (
                renderPrivateElement(
                  <React.Suspense
                    fallback={
                      <div className="page-content" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', minHeight: 240 }}>
                        <Loader2 size={22} style={{ animation: 'spin 1s linear infinite', color: 'var(--color-accent)' }} />
                      </div>
                    }
                  >
                    <DiagnosticsPage
                      isBackendOnline={isBackendOnline}
                      onRefreshHealth={setIsBackendOnline}
                    />
                  </React.Suspense>
                )
              ) : (
                <Navigate to="/settings" replace />
              )
            }
          />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </div>

      {/* Upload Dialog Modal (only open when authenticated) */}
      <UploadDialog
        open={Boolean(user) && isUploadOpen}
        initialTab={uploadInitialTab}
        initialDraft={uploadDraft}
        maxUploadSizeMb={publicOverview?.public_capabilities?.max_upload_size_mb}
        maxDurationSeconds={publicOverview?.public_capabilities?.max_duration_seconds}
        maxUrlDownloadSizeMb={publicOverview?.public_capabilities?.max_url_download_size_mb}
        onClose={() => {
          setIsUploadOpen(false);
          setUploadDraft(null);
        }}
        onUploadSuccess={handleUploadSuccess}
      />

      {/* Authentication Modal */}
      <AuthDialog
        open={authDialog.open}
        initialMode={authDialog.mode}
        promptMessage={authDialog.promptMessage}
        onClose={() => setAuthDialog((prev) => ({ ...prev, open: false, pendingUploadTab: null }))}
        onSuccess={(authedUser) => handleAuthSuccess(authedUser, authDialog.pendingUploadTab)}
      />

      {/* Deletion Confirmation Dialog */}
      <ConfirmDialog
        open={Boolean(deleteTargetId)}
        title="Delete Recording"
        message={`Are you sure you want to delete "${targetRecordingForDelete?.original_filename || 'this recording'}"? This will permanently delete the file, its transcript, and all saved questions and answers.`}
        confirmLabel={isDeleting ? 'Deleting…' : 'Delete Recording'}
        confirmVariant="btn-danger"
        onConfirm={handleConfirmDelete}
        onCancel={() => {
          if (!isDeleting) setDeleteTargetId(null);
        }}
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
