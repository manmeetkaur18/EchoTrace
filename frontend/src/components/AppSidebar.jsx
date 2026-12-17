import React, { useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import {
  LayoutDashboard,
  FolderOpen,
  Search,
  Settings,
  Sparkles,
  GraduationCap,
  Upload,
  LogIn,
  UserPlus,
  LogOut,
  Zap,
  X,
} from 'lucide-react';

export default function AppSidebar({
  user,
  isBackendOnline,
  recordingsCount,
  sidebarOpen,
  setSidebarOpen,
  onRequestUpload,
  onLogout,
}) {
  const closeMobile = () => setSidebarOpen(false);

  useEffect(() => {
    if (!sidebarOpen) return;
    const onKeyDown = (e) => {
      if (e.key === 'Escape') {
        setSidebarOpen(false);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [sidebarOpen, setSidebarOpen]);

  return (
    <>
      {/* Mobile overlay */}
      <div
        className={`sidebar-overlay ${sidebarOpen ? 'visible' : ''}`}
        onClick={closeMobile}
        aria-hidden="true"
      />

      <aside className={`app-sidebar ${sidebarOpen ? 'open' : ''}`} aria-label="Main navigation">
        {/* Logo */}
        <div className="sidebar-logo">
          <div className="sidebar-logo-icon" aria-hidden="true">
            <Zap size={16} color="#fff" strokeWidth={2.5} />
          </div>
          <div>
            <div className="sidebar-logo-name">EchoTrace</div>
            <div className="sidebar-logo-tagline">Searchable Recordings</div>
          </div>
          <button
            className="btn btn-ghost btn-icon btn-sm sidebar-close-btn"
            onClick={closeMobile}
            aria-label="Close sidebar"
          >
            <X size={16} />
          </button>
        </div>

        {/* Navigation */}
        <nav className="sidebar-nav" aria-label="Application navigation">
          <span className="sidebar-nav-label">Navigation</span>

          <NavLink
            to="/"
            end
            className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
            onClick={closeMobile}
          >
            <LayoutDashboard size={15} className="nav-icon" />
            <span>Dashboard</span>
          </NavLink>

          {!user ? (
            <>
              <NavLink
                to="/features"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
              >
                <Sparkles size={15} className="nav-icon" />
                <span>Features</span>
              </NavLink>

              <NavLink
                to="/study"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
                title="AI-powered academic tutor with math, biology, CS, engineering, and diagrams"
              >
                <GraduationCap size={15} className="nav-icon" />
                <span>Study Mode</span>
              </NavLink>

              <button
                type="button"
                className="sidebar-nav-item"
                style={{ width: '100%', textAlign: 'left', border: 'none', background: 'transparent', cursor: 'pointer' }}
                title="Upload a file or add a supported link"
                onClick={() => {
                  closeMobile();
                  onRequestUpload?.('file');
                }}
              >
                <Upload size={15} className="nav-icon" />
                <span>Add Recording</span>
              </button>

              <span className="sidebar-nav-label" style={{ marginTop: 'var(--space-3)' }}>Account</span>

              <NavLink
                to="/login"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
              >
                <LogIn size={15} className="nav-icon" />
                <span>Login</span>
              </NavLink>

              <NavLink
                to="/signup"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
              >
                <UserPlus size={15} className="nav-icon" />
                <span>Sign Up</span>
              </NavLink>
            </>
          ) : (
            <>
              <NavLink
                to="/recordings"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
              >
                <FolderOpen size={15} className="nav-icon" />
                <span>My Recordings</span>
                {recordingsCount > 0 && <span className="nav-badge">{recordingsCount}</span>}
              </NavLink>

              <button
                type="button"
                className="sidebar-nav-item"
                style={{ width: '100%', textAlign: 'left', border: 'none', background: 'transparent', cursor: 'pointer' }}
                title="Upload a file or add a supported link"
                onClick={() => {
                  closeMobile();
                  onRequestUpload?.('file');
                }}
              >
                <Upload size={15} className="nav-icon" />
                <span>Add Recording</span>
              </button>

              <NavLink
                to="/search"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
                title="Search transcripts and ask questions"
              >
                <Search size={15} className="nav-icon" />
                <span>Search &amp; Q&amp;A</span>
              </NavLink>

              <NavLink
                to="/study"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
                title="Academic tutor for math, biology, CS, engineering, diagrams & references"
              >
                <GraduationCap size={15} className="nav-icon" />
                <span>Study Mode</span>
              </NavLink>

              <NavLink
                to="/settings"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
                title="Manage account, preferences, privacy, and help"
              >
                <Settings size={15} className="nav-icon" />
                <span>Settings</span>
              </NavLink>
            </>
          )}
        </nav>

        {/* Footer — User Profile + API status */}
        <div className="sidebar-footer" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          {user && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 'var(--space-2)',
                padding: 'var(--space-2)',
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-bg-surface)',
                border: '1px solid var(--color-border-subtle)',
              }}
            >
              <div style={{ minWidth: 0 }}>
                <p className="truncate" style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  {user.name}
                </p>
                <p className="truncate" style={{ fontSize: '10px', color: 'var(--color-text-muted)' }}>
                  {user.email}
                </p>
              </div>
              <button
                type="button"
                className="btn btn-ghost btn-icon btn-sm"
                onClick={() => {
                  closeMobile();
                  onLogout?.();
                }}
                title="Log out"
                aria-label="Log out"
              >
                <LogOut size={14} />
              </button>
            </div>
          )}

          <div
            className="sidebar-status"
            title={
              isBackendOnline
                ? 'Your workspace is connected and ready.'
                : 'Workspace service is currently unreachable.'
            }
          >
            <span className={`status-dot ${isBackendOnline ? 'online' : 'offline'}`} />
            <span>{isBackendOnline ? 'Service ready' : 'Service offline'}</span>
          </div>
        </div>
      </aside>
    </>
  );
}
