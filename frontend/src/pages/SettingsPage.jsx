import React, { useState, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  User,
  SlidersHorizontal,
  Shield,
  Lock,
  HelpCircle,
  CheckCircle2,
  AlertTriangle,
  Loader2,
  Sun,
  Moon,
  Monitor,
  Columns2,
  Maximize2,
  FileText,
  Trash2,
  LogOut,
  Eye,
  EyeOff,
  ExternalLink,
  Keyboard,
  ChevronDown,
  ChevronUp,
  MessageSquareOff,
} from 'lucide-react';
import {
  updateUserProfile,
  changeUserPassword,
  fetchSessionSummary,
  logoutOtherSessions,
  clearRecordingRAGHistory,
  getYouTubeOAuthStatus,
  getYouTubeAuthorizeUrl,
  disconnectYouTubeOAuth,
} from '../api';
import {
  getThemePreference,
  setThemePreference,
  getWorkspaceLayoutPreference,
  setWorkspaceLayoutPreference,
  getTranscriptAutoFollowPreference,
  setTranscriptAutoFollowPreference,
} from '../utils/preferences';
import { useToast } from '../contexts/ToastContext';
import ConfirmDialog from '../components/ConfirmDialog';
import EmptyState from '../components/EmptyState';

const SETTINGS_SECTIONS = [
  { id: 'account', label: 'Account', icon: User },
  { id: 'preferences', label: 'Preferences', icon: SlidersHorizontal },
  { id: 'privacy', label: 'Privacy & Data', icon: Shield },
  { id: 'security', label: 'Security', icon: Lock },
  { id: 'help', label: 'Help', icon: HelpCircle },
];

function formatMemberDate(unixSeconds) {
  if (!unixSeconds || isNaN(unixSeconds)) return '—';
  return new Date(unixSeconds * 1000).toLocaleDateString(undefined, {
    month: 'long',
    day: 'numeric',
    year: 'numeric',
  });
}

function formatTotalRuntime(recordings) {
  const totalSec = recordings.reduce((sum, r) => sum + (r.duration_seconds || 0), 0);
  if (!totalSec) return '0 minutes';
  const mins = Math.round(totalSec / 60);
  if (mins < 60) return `${mins} minute${mins === 1 ? '' : 's'}`;
  const hrs = Math.floor(mins / 60);
  const rem = mins % 60;
  return rem > 0 ? `${hrs}h ${rem}m` : `${hrs} hour${hrs === 1 ? '' : 's'}`;
}

export default function SettingsPage({
  user,
  recordings = [],
  onUserUpdate,
  onDeleteRecording,
  onLogout,
}) {
  const navigate = useNavigate();
  const { addToast } = useToast();
  const [activeSection, setActiveSection] = useState('account');

  // Account form state
  const [displayName, setDisplayName] = useState(user?.name || '');
  const [isSavingProfile, setIsSavingProfile] = useState(false);
  const [profileFeedback, setProfileFeedback] = useState(null);
  const [ytOAuthStatus, setYtOAuthStatus] = useState(null);
  const [isLoadingYtOAuth, setIsLoadingYtOAuth] = useState(false);

  useEffect(() => {
    setDisplayName(user?.name || '');
  }, [user?.name]);

  useEffect(() => {
    let mounted = true;
    const params = new URLSearchParams(window.location.search);
    const oauthResult = params.get('youtube_oauth');
    if (oauthResult === 'connected') {
      const ch = params.get('channel');
      addToast(ch ? `Connected YouTube channel: ${ch}` : 'Google account connected for YouTube captions.', 'success');
      window.history.replaceState({}, document.title, window.location.pathname);
    } else if (oauthResult === 'error') {
      addToast('Google YouTube authorization did not complete. Please verify permissions and try again.', 'error');
      window.history.replaceState({}, document.title, window.location.pathname);
    }

    setIsLoadingYtOAuth(true);
    getYouTubeOAuthStatus()
      .then((data) => {
        if (mounted) setYtOAuthStatus(data);
      })
      .catch(() => {
        if (mounted) setYtOAuthStatus(null);
      })
      .finally(() => {
        if (mounted) setIsLoadingYtOAuth(false);
      });
    return () => {
      mounted = false;
    };
  }, [addToast]);

  const handleConnectYouTubeOAuth = async () => {
    try {
      const data = await getYouTubeAuthorizeUrl('/settings');
      if (data?.authorize_url) {
        window.location.href = data.authorize_url;
      }
    } catch (err) {
      addToast(err.message || 'Google YouTube OAuth is not configured on this server.', 'error');
    }
  };

  const handleDisconnectYouTubeOAuth = async () => {
    setIsLoadingYtOAuth(true);
    try {
      await disconnectYouTubeOAuth();
      const updated = await getYouTubeOAuthStatus();
      setYtOAuthStatus(updated);
      addToast('Disconnected Google YouTube caption access.', 'info');
    } catch (err) {
      addToast(err.message || 'Could not disconnect Google account.', 'error');
    } finally {
      setIsLoadingYtOAuth(false);
    }
  };

  // Preferences state
  const [themePref, setThemePref] = useState(getThemePreference);
  const [layoutPref, setLayoutPref] = useState(getWorkspaceLayoutPreference);
  const [autoFollowPref, setAutoFollowPref] = useState(getTranscriptAutoFollowPreference);

  // Privacy & Data actions state
  const [clearHistoryTarget, setClearHistoryTarget] = useState(null);
  const [isClearingHistory, setIsClearingHistory] = useState(false);

  // Security state
  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showCurrentPw, setShowCurrentPw] = useState(false);
  const [showNewPw, setShowNewPw] = useState(false);
  const [isChangingPassword, setIsChangingPassword] = useState(false);
  const [passwordFeedback, setPasswordFeedback] = useState(null);

  const [activeSessions, setActiveSessions] = useState(null);
  const [isLoadingSessions, setIsLoadingSessions] = useState(false);
  const [confirmLogoutOthers, setConfirmLogoutOthers] = useState(false);
  const [isRevokingOthers, setIsRevokingOthers] = useState(false);

  // Help accordion state
  const [openHelpId, setOpenHelpId] = useState('getting-started');

  useEffect(() => {
    if (activeSection !== 'security') return;
    let mounted = true;
    setIsLoadingSessions(true);
    fetchSessionSummary()
      .then((data) => {
        if (mounted) setActiveSessions(data.active_sessions);
      })
      .catch(() => {
        if (mounted) setActiveSessions(null);
      })
      .finally(() => {
        if (mounted) setIsLoadingSessions(false);
      });
    return () => {
      mounted = false;
    };
  }, [activeSection]);

  const handleSaveProfile = async (e) => {
    e.preventDefault();
    const cleaned = displayName.trim().replace(/\s+/g, ' ');
    if (cleaned.length < 2 || cleaned.length > 80) {
      setProfileFeedback({ type: 'danger', text: 'Display name must be between 2 and 80 characters.' });
      return;
    }
    setIsSavingProfile(true);
    setProfileFeedback(null);
    try {
      const updated = await updateUserProfile({ name: cleaned });
      onUserUpdate?.(updated);
      setProfileFeedback({ type: 'success', text: 'Your profile name has been updated.' });
      addToast('Profile updated.', 'success');
    } catch (err) {
      setProfileFeedback({ type: 'danger', text: err.message || 'Could not save profile changes.' });
    } finally {
      setIsSavingProfile(false);
    }
  };

  const handleThemeChange = (nextTheme) => {
    const applied = setThemePreference(nextTheme);
    setThemePref(applied);
    addToast(`Appearance set to ${applied}.`, 'info');
  };

  const handleLayoutChange = (nextLayout) => {
    const saved = setWorkspaceLayoutPreference(nextLayout);
    setLayoutPref(saved);
    addToast('Default workspace layout updated.', 'info');
  };

  const handleAutoFollowChange = (enabled) => {
    const saved = setTranscriptAutoFollowPreference(enabled);
    setAutoFollowPref(saved);
    addToast(`Transcript auto-scroll ${saved ? 'enabled' : 'disabled'}.`, 'info');
  };

  const handleClearHistory = async () => {
    if (!clearHistoryTarget) return;
    setIsClearingHistory(true);
    try {
      await clearRecordingRAGHistory(clearHistoryTarget.recording_id);
      addToast(`Cleared saved Q&A history for "${clearHistoryTarget.original_filename}".`, 'success');
      setClearHistoryTarget(null);
    } catch (err) {
      addToast(err.message || 'Could not clear Q&A history.', 'error');
    } finally {
      setIsClearingHistory(false);
    }
  };

  const handleChangePassword = async (e) => {
    e.preventDefault();
    setPasswordFeedback(null);

    if (!currentPassword) {
      setPasswordFeedback({ type: 'danger', text: 'Please enter your current password.' });
      return;
    }
    if (newPassword.length < 8) {
      setPasswordFeedback({ type: 'danger', text: 'New password must be at least 8 characters long.' });
      return;
    }
    if (newPassword !== confirmPassword) {
      setPasswordFeedback({ type: 'danger', text: 'New passwords do not match.' });
      return;
    }
    if (currentPassword === newPassword) {
      setPasswordFeedback({ type: 'danger', text: 'Choose a new password different from your current one.' });
      return;
    }

    setIsChangingPassword(true);
    try {
      const res = await changeUserPassword({ currentPassword, newPassword });
      if (res?.user) onUserUpdate?.(res.user);
      setCurrentPassword('');
      setNewPassword('');
      setConfirmPassword('');
      setActiveSessions(1);
      setPasswordFeedback({
        type: 'success',
        text: 'Password updated. Other devices have been signed out for your security.',
      });
      addToast('Password changed successfully.', 'success');
    } catch (err) {
      setPasswordFeedback({ type: 'danger', text: err.message || 'Could not update password.' });
    } finally {
      setIsChangingPassword(false);
    }
  };

  const handleRevokeOtherSessions = async () => {
    setIsRevokingOthers(true);
    try {
      const res = await logoutOtherSessions();
      setActiveSessions(res.active_sessions);
      setConfirmLogoutOthers(false);
      addToast(
        res.revoked_count > 0
          ? `Signed out ${res.revoked_count} other active session${res.revoked_count === 1 ? '' : 's'}.`
          : 'No other active sessions were signed in.',
        'success'
      );
    } catch (err) {
      addToast(err.message || 'Failed to sign out other sessions.', 'error');
    } finally {
      setIsRevokingOthers(false);
    }
  };

  const helpTopics = [
    {
      id: 'getting-started',
      title: 'Getting started with EchoTrace',
      body: 'Start by uploading an audio or video file or pasting a supported link from the Dashboard. Once processing finishes, open the recording to read its synced transcript and ask questions in plain English.',
    },
    {
      id: 'uploading',
      title: 'How uploading and links work',
      body: 'You can upload MP4, MOV, MKV, WebM, AVI, or M4V videos and MP3, WAV, M4A, OGG, FLAC, or AAC audio files (up to 1 GB / 3 hours) directly from your computer or phone. You can also import supported public links or transcripts from the Add Recording modal.',
    },
    {
      id: 'search-qa',
      title: 'How to search and verify answers',
      body: 'Visit Search & Q&A or use the panel inside any recording workspace. Ask specific questions—including follow-ups like what happened before or after a topic—and click any timestamp pill to hear that exact moment.',
    },
    {
      id: 'shortcuts',
      title: 'Keyboard shortcuts',
      body: 'Press Enter in the question box to submit a question, press Shift + Enter for a new line, and press Enter or Space on any transcript line to jump playback to that timestamp.',
    },
  ];

  const readyCount = recordings.filter((r) => r.status === 'ready').length;

  return (
    <div className="page-content">
      <div className="settings-shell">
        {/* Section Navigation */}
        <nav className="settings-nav" aria-label="Settings sections">
          {SETTINGS_SECTIONS.map((sec) => {
            const Icon = sec.icon;
            const active = activeSection === sec.id;
            return (
              <button
                key={sec.id}
                type="button"
                className={`settings-nav-item${active ? ' active' : ''}`}
                onClick={() => setActiveSection(sec.id)}
                aria-current={active ? 'page' : undefined}
              >
                <Icon size={15} />
                <span>{sec.label}</span>
              </button>
            );
          })}
        </nav>

        {/* Active Section Panel */}
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)', minWidth: 0 }}>
          {activeSection === 'account' && (
            <section className="card animate-fade-up" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
              <div>
                <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  Account Profile
                </h2>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                  Manage your personal profile information for EchoTrace.
                </p>
              </div>

              <form onSubmit={handleSaveProfile} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <label htmlFor="settings-display-name" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-secondary)' }}>
                    Display Name
                  </label>
                  <input
                    id="settings-display-name"
                    type="text"
                    className="input"
                    value={displayName}
                    onChange={(e) => {
                      setDisplayName(e.target.value);
                      if (profileFeedback) setProfileFeedback(null);
                    }}
                    minLength={2}
                    maxLength={80}
                    required
                    disabled={isSavingProfile}
                  />
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  <label htmlFor="settings-email" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-secondary)' }}>
                    Email Address
                  </label>
                  <input
                    id="settings-email"
                    type="email"
                    className="input"
                    value={user?.email || ''}
                    disabled
                    readOnly
                  />
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                    Used to sign in and keep your recordings private to your account.
                  </span>
                </div>

                <div
                  className="grid-auto-170"
                  style={{
                    background: 'var(--color-bg-elevated)',
                    padding: 'var(--space-3) var(--space-4)',
                    borderRadius: 'var(--radius-lg)',
                    border: '1px solid var(--color-border-subtle)',
                  }}
                >
                  <div>
                    <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Member Since</span>
                    <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', marginTop: 2 }}>
                      {formatMemberDate(user?.created_at)}
                    </p>
                  </div>
                  <div>
                    <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Saved Recordings</span>
                    <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', marginTop: 2 }}>
                      {recordings.length} recording{recordings.length === 1 ? '' : 's'}
                    </p>
                  </div>
                </div>

                {profileFeedback && (
                  <div className={`alert alert-${profileFeedback.type}`}>
                    {profileFeedback.type === 'success' ? (
                      <CheckCircle2 size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                    ) : (
                      <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                    )}
                    <div className="alert-body">
                      <p className="alert-message">{profileFeedback.text}</p>
                    </div>
                  </div>
                )}

                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    onClick={() => setActiveSection('security')}
                  >
                    <Lock size={13} /> Need to change your password?
                  </button>
                  <button
                    type="submit"
                    className="btn btn-primary"
                    disabled={isSavingProfile || displayName.trim().replace(/\s+/g, ' ') === (user?.name || '')}
                  >
                    {isSavingProfile ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Saving…</> : 'Save Changes'}
                  </button>
                </div>
              </form>

              <div
                style={{
                  marginTop: 'var(--space-3)',
                  paddingTop: 'var(--space-4)',
                  borderTop: '1px solid var(--color-border-subtle)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 'var(--space-2)',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
                  <div>
                    <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                      YouTube Captions Access (Videos You Manage)
                    </p>
                    <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                      Connect Google OAuth (`youtube.force-ssl`) to import official captions automatically for YouTube videos you own or manage. Third-party videos use the embedded player + Import Transcript or Upload Video File.
                    </p>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                    {isLoadingYtOAuth ? (
                      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Checking…</span>
                    ) : ytOAuthStatus?.connected ? (
                      <>
                        <span className="badge badge-ready" style={{ fontSize: 11 }}>
                          Connected{ytOAuthStatus.channel_title ? `: ${ytOAuthStatus.channel_title}` : ''}
                        </span>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={handleDisconnectYouTubeOAuth}
                        >
                          Disconnect
                        </button>
                      </>
                    ) : ytOAuthStatus?.oauth_configured ? (
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={handleConnectYouTubeOAuth}
                      >
                        <ExternalLink size={12} /> Connect Google Account
                      </button>
                    ) : (
                      <span className="badge badge-default" style={{ fontSize: 11 }}>
                        OAuth Not Configured on Server
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </section>
          )}

          {activeSection === 'preferences' && (
            <section className="card animate-fade-up" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
              <div>
                <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  Preferences
                </h2>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                  Customize how EchoTrace looks and behaves on this browser. Changes apply immediately.
                </p>
              </div>

              {/* Appearance */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                  Appearance
                </span>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                  Choose dark mode, light mode, or match your device setting.
                </p>
                <div className="choice-group" role="radiogroup" aria-label="Appearance theme">
                  {[
                    { id: 'dark', label: 'Dark', desc: 'Low-glare studio look', Icon: Moon },
                    { id: 'light', label: 'Light', desc: 'Crisp daytime reading', Icon: Sun },
                    { id: 'system', label: 'System', desc: 'Follow OS theme', Icon: Monitor },
                  ].map(({ id, label, desc, Icon }) => (
                    <button
                      key={id}
                      type="button"
                      role="radio"
                      aria-checked={themePref === id}
                      className={`choice-btn${themePref === id ? ' active' : ''}`}
                      onClick={() => handleThemeChange(id)}
                    >
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                        <Icon size={14} /> {label}
                      </span>
                      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>{desc}</span>
                    </button>
                  ))}
                </div>
              </div>

              {/* Default Workspace Layout */}
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', paddingTop: 'var(--space-4)', borderTop: '1px solid var(--color-border-subtle)' }}>
                <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                  Default Recording Layout
                </span>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                  Choose how the player, transcript, and Q&amp;A are arranged when you open a recording.
                </p>
                <div className="choice-group" role="radiogroup" aria-label="Default workspace layout">
                  {[
                    { id: 'side-by-side', label: 'Side by Side', desc: 'Balanced view', Icon: Columns2 },
                    { id: 'focus-video', label: 'Focus Mode', desc: 'Larger player & Q&A', Icon: Maximize2 },
                    { id: 'transcript-focus', label: 'Transcript Focus', desc: 'Wider reading panel', Icon: FileText },
                  ].map(({ id, label, desc, Icon }) => (
                    <button
                      key={id}
                      type="button"
                      role="radio"
                      aria-checked={layoutPref === id}
                      className={`choice-btn${layoutPref === id ? ' active' : ''}`}
                      onClick={() => handleLayoutChange(id)}
                    >
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                        <Icon size={14} /> {label}
                      </span>
                      <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>{desc}</span>
                    </button>
                  ))}
                </div>
              </div>

              {/* Transcript Auto-Follow */}
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 'var(--space-4)',
                  paddingTop: 'var(--space-4)',
                  borderTop: '1px solid var(--color-border-subtle)',
                  flexWrap: 'wrap',
                }}
              >
                <div style={{ maxWidth: 460 }}>
                  <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                    Auto-scroll transcript during playback
                  </p>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                    Keep the spoken line centered automatically while listening to or watching a recording.
                  </p>
                </div>
                <button
                  type="button"
                  role="switch"
                  aria-checked={autoFollowPref}
                  className={`btn btn-sm ${autoFollowPref ? 'btn-primary' : 'btn-secondary'}`}
                  onClick={() => handleAutoFollowChange(!autoFollowPref)}
                >
                  {autoFollowPref ? 'Enabled' : 'Disabled'}
                </button>
              </div>
            </section>
          )}

          {activeSection === 'privacy' && (
            <section className="card animate-fade-up" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
              <div>
                <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  Privacy &amp; Data
                </h2>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                  Review and manage your uploaded recordings and saved conversations.
                </p>
              </div>

              <div className="alert alert-success">
                <Shield size={16} style={{ flexShrink: 0, marginTop: 2 }} />
                <div className="alert-body">
                  <p className="alert-title">Private to your account</p>
                  <p className="alert-message">
                    Only you can view, search, or ask questions about your uploaded recordings. Deleting a recording permanently removes its audio or video file, transcript, and saved Q&amp;A history.
                  </p>
                </div>
              </div>

              <div
                className="grid-auto-170"
                style={{
                  background: 'var(--color-bg-elevated)',
                  padding: 'var(--space-4)',
                  borderRadius: 'var(--radius-lg)',
                  border: '1px solid var(--color-border-subtle)',
                }}
              >
                <div>
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Total Recordings</span>
                  <p style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', marginTop: 2 }}>{recordings.length}</p>
                </div>
                <div>
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Ready for Q&amp;A</span>
                  <p style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', marginTop: 2 }}>{readyCount}</p>
                </div>
                <div>
                  <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Total Length</span>
                  <p style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', marginTop: 2 }}>{formatTotalRuntime(recordings)}</p>
                </div>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                  <h3 style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                    Manage Your Recordings
                  </h3>
                  <button type="button" className="btn btn-secondary btn-sm" onClick={() => navigate('/recordings')}>
                    Open Full Library <ExternalLink size={12} />
                  </button>
                </div>

                {recordings.length === 0 ? (
                  <EmptyState
                    icon={<Shield size={20} />}
                    title="No stored recordings yet"
                    description="When you upload a file or add a link, you can manage or delete it here."
                  />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-lg)', overflow: 'hidden' }}>
                    {recordings.map((rec, idx) => (
                      <div
                        key={rec.recording_id}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 'var(--space-3)',
                          padding: 'var(--space-3) var(--space-4)',
                          borderBottom: idx === recordings.length - 1 ? 'none' : '1px solid var(--color-border-subtle)',
                          flexWrap: 'wrap',
                        }}
                      >
                        <div style={{ minWidth: 0, flex: '1 1 200px' }}>
                          <p className="truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)' }}>
                            {rec.original_filename}
                          </p>
                          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', textTransform: 'capitalize' }}>
                            Status: {rec.status === 'uploaded' ? 'Queued' : rec.status === 'waiting_for_transcript' ? 'Waiting for transcript' : rec.status}
                          </p>
                        </div>

                        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
                          {rec.status === 'ready' && (
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => setClearHistoryTarget(rec)}
                              title="Clear saved Q&A history while keeping the recording"
                            >
                              <MessageSquareOff size={13} /> Clear Q&amp;A
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-danger btn-sm"
                            onClick={() => onDeleteRecording?.(rec.recording_id)}
                            disabled={rec.status === 'processing'}
                            title={
                              rec.status === 'processing'
                                ? 'Cannot delete while processing'
                                : 'Permanently delete this recording'
                            }
                          >
                            <Trash2 size={13} /> Delete
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          )}

          {activeSection === 'security' && (
            <div className="animate-fade-up" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-5)' }}>
              {/* Change Password Card */}
              <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
                <div>
                  <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                    Change Password
                  </h2>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                    Update your password anytime. Updating your password signs out any other active sessions.
                  </p>
                </div>

                <form onSubmit={handleChangePassword} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <label htmlFor="sec-current-pw" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-secondary)' }}>
                      Current Password
                    </label>
                    <div style={{ position: 'relative' }}>
                      <input
                        id="sec-current-pw"
                        type={showCurrentPw ? 'text' : 'password'}
                        className="input"
                        style={{ paddingRight: 38 }}
                        value={currentPassword}
                        onChange={(e) => setCurrentPassword(e.target.value)}
                        autoComplete="current-password"
                        required
                        disabled={isChangingPassword}
                      />
                      <button
                        type="button"
                        className="btn btn-ghost btn-icon btn-sm"
                        style={{ position: 'absolute', right: 4, top: '50%', transform: 'translateY(-50%)', width: 28, height: 28 }}
                        onClick={() => setShowCurrentPw((v) => !v)}
                        aria-label={showCurrentPw ? 'Hide current password' : 'Show current password'}
                      >
                        {showCurrentPw ? <EyeOff size={14} /> : <Eye size={14} />}
                      </button>
                    </div>
                  </div>

                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <label htmlFor="sec-new-pw" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-secondary)' }}>
                      New Password (minimum 8 characters)
                    </label>
                    <div style={{ position: 'relative' }}>
                      <input
                        id="sec-new-pw"
                        type={showNewPw ? 'text' : 'password'}
                        className="input"
                        style={{ paddingRight: 38 }}
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        autoComplete="new-password"
                        minLength={8}
                        required
                        disabled={isChangingPassword}
                      />
                      <button
                        type="button"
                        className="btn btn-ghost btn-icon btn-sm"
                        style={{ position: 'absolute', right: 4, top: '50%', transform: 'translateY(-50%)', width: 28, height: 28 }}
                        onClick={() => setShowNewPw((v) => !v)}
                        aria-label={showNewPw ? 'Hide new password' : 'Show new password'}
                      >
                        {showNewPw ? <EyeOff size={14} /> : <Eye size={14} />}
                      </button>
                    </div>
                  </div>

                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <label htmlFor="sec-confirm-pw" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-secondary)' }}>
                      Confirm New Password
                    </label>
                    <input
                      id="sec-confirm-pw"
                      type={showNewPw ? 'text' : 'password'}
                      className="input"
                      value={confirmPassword}
                      onChange={(e) => setConfirmPassword(e.target.value)}
                      autoComplete="new-password"
                      minLength={8}
                      required
                      disabled={isChangingPassword}
                    />
                  </div>

                  {passwordFeedback && (
                    <div className={`alert alert-${passwordFeedback.type}`}>
                      {passwordFeedback.type === 'success' ? (
                        <CheckCircle2 size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                      ) : (
                        <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 1 }} />
                      )}
                      <div className="alert-body">
                        <p className="alert-message">{passwordFeedback.text}</p>
                      </div>
                    </div>
                  )}

                  <div style={{ display: 'flex', justifyContent: 'flex-end', paddingTop: 'var(--space-1)' }}>
                    <button type="submit" className="btn btn-primary" disabled={isChangingPassword}>
                      {isChangingPassword ? <><Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} /> Updating…</> : 'Update Password'}
                    </button>
                  </div>
                </form>
              </section>

              {/* Sessions & Sign Out Card */}
              <section className="card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
                <div>
                  <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)' }}>
                    Active Sessions
                  </h3>
                  <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                    Manage where your account is currently signed in.
                  </p>
                </div>

                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 'var(--space-3)',
                    flexWrap: 'wrap',
                    background: 'var(--color-bg-elevated)',
                    padding: 'var(--space-4)',
                    borderRadius: 'var(--radius-lg)',
                    border: '1px solid var(--color-border-subtle)',
                  }}
                >
                  <div>
                    <p style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)' }}>
                      {isLoadingSessions
                        ? 'Checking active sessions…'
                        : activeSessions != null
                          ? `${activeSessions} active session${activeSessions === 1 ? '' : 's'} on your account`
                          : 'Signed in on this browser'}
                    </p>
                    <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                      If you signed in on another computer or browser, you can sign out those sessions remotely.
                    </p>
                  </div>

                  <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setConfirmLogoutOthers(true)}
                      disabled={isRevokingOthers || activeSessions === 1}
                      title={
                        activeSessions === 1
                          ? 'Only your current session is active'
                          : 'Sign out every other browser or device'
                      }
                    >
                      Sign Out Other Devices
                    </button>
                    <button
                      type="button"
                      className="btn btn-danger btn-sm"
                      onClick={onLogout}
                    >
                      <LogOut size={13} /> Sign Out
                    </button>
                  </div>
                </div>
              </section>
            </div>
          )}

          {activeSection === 'help' && (
            <section className="card animate-fade-up" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
              <div>
                <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  Help &amp; Quick Guide
                </h2>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 2 }}>
                  Everything you need to know to upload recordings, read transcripts, and ask questions.
                </p>
              </div>

              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                {helpTopics.map((topic) => {
                  const isOpen = openHelpId === topic.id;
                  return (
                    <div
                      key={topic.id}
                      style={{
                        border: '1px solid var(--color-border-subtle)',
                        borderRadius: 'var(--radius-lg)',
                        background: 'var(--color-bg-elevated)',
                        overflow: 'hidden',
                      }}
                    >
                      <button
                        type="button"
                        onClick={() => setOpenHelpId(isOpen ? '' : topic.id)}
                        aria-expanded={isOpen}
                        style={{
                          width: '100%',
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 'var(--space-3)',
                          padding: 'var(--space-3) var(--space-4)',
                          border: 'none',
                          background: 'transparent',
                          color: 'var(--color-text-primary)',
                          fontSize: 'var(--text-sm)',
                          fontWeight: 'var(--weight-semibold)',
                          fontFamily: 'var(--font-sans)',
                          cursor: 'pointer',
                          textAlign: 'left',
                        }}
                      >
                        <span>{topic.title}</span>
                        {isOpen ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
                      </button>
                      {isOpen && (
                        <div style={{ padding: '0 var(--space-4) var(--space-4)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                          {topic.body}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              {/* Keyboard Shortcuts Reference */}
              <div
                style={{
                  background: 'var(--color-bg-elevated)',
                  border: '1px solid var(--color-border-subtle)',
                  borderRadius: 'var(--radius-lg)',
                  padding: 'var(--space-4)',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 'var(--space-2)',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 4 }}>
                  <Keyboard size={15} color="var(--color-text-muted)" />
                  <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)' }}>
                    Workspace Shortcuts
                  </span>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)', fontSize: 'var(--text-xs)' }}>
                  <span style={{ color: 'var(--color-text-secondary)' }}>Send a question</span>
                  <kbd style={{ background: 'var(--color-bg-input)', border: '1px solid var(--color-border-default)', padding: '2px 8px', borderRadius: 'var(--radius-sm)', fontFamily: 'var(--font-mono)' }}>Enter</kbd>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)', fontSize: 'var(--text-xs)' }}>
                  <span style={{ color: 'var(--color-text-secondary)' }}>Add a line break in your question</span>
                  <kbd style={{ background: 'var(--color-bg-input)', border: '1px solid var(--color-border-default)', padding: '2px 8px', borderRadius: 'var(--radius-sm)', fontFamily: 'var(--font-mono)' }}>Shift + Enter</kbd>
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)', fontSize: 'var(--text-xs)' }}>
                  <span style={{ color: 'var(--color-text-secondary)' }}>Jump playback to a spoken moment</span>
                  <span style={{ color: 'var(--color-text-muted)' }}>Click any timestamp or transcript line</span>
                </div>
              </div>
            </section>
          )}
        </div>
      </div>

      {/* Clear Q&A History Confirmation */}
      <ConfirmDialog
        open={Boolean(clearHistoryTarget)}
        title="Clear Saved Q&A History"
        message={`Clear all saved questions and answers for "${clearHistoryTarget?.original_filename || 'this recording'}"? Your recording and transcript will stay intact.`}
        confirmLabel={isClearingHistory ? 'Clearing…' : 'Clear History'}
        confirmVariant="btn-danger"
        onConfirm={handleClearHistory}
        onCancel={() => {
          if (!isClearingHistory) setClearHistoryTarget(null);
        }}
      />

      {/* Sign Out Other Sessions Confirmation */}
      <ConfirmDialog
        open={confirmLogoutOthers}
        title="Sign Out Other Devices"
        message="This will sign out every other active session on your account while keeping you signed in right here."
        confirmLabel={isRevokingOthers ? 'Signing out…' : 'Sign Out Others'}
        confirmVariant="btn-danger"
        onConfirm={handleRevokeOtherSessions}
        onCancel={() => {
          if (!isRevokingOthers) setConfirmLogoutOthers(false);
        }}
      />
    </div>
  );
}
