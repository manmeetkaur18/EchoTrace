import React from 'react';
import { NavLink } from 'react-router-dom';
import {
  LayoutDashboard,
  FolderOpen,
  Search,
  Settings,
  Sparkles,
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
            <div className="sidebar-logo-tagline">AI Evidence Retrieval</div>
          </div>
          <button
            className="btn btn-ghost btn-icon btn-sm hamburger-btn"
            style={{ marginLeft: 'auto', display: 'flex' }}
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

              <button
                type="button"
                className="sidebar-nav-item"
                style={{ width: '100%', textAlign: 'left', border: 'none', background: 'transparent', cursor: 'pointer' }}
                onClick={() => {
                  closeMobile();
                  onRequestUpload?.();
                }}
              >
                <Upload size={15} className="nav-icon" />
                <span>Upload</span>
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
                onClick={() => {
                  closeMobile();
                  onRequestUpload?.();
                }}
              >
                <Upload size={15} className="nav-icon" />
                <span>Upload</span>
              </button>

              <NavLink
                to="/search"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
              >
                <Search size={15} className="nav-icon" />
                <span>AI Search</span>
              </NavLink>

              <NavLink
                to="/settings"
                className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
                onClick={closeMobile}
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

          <div className="sidebar-status">
            <span className={`status-dot ${isBackendOnline ? 'online' : 'offline'}`} />
            <span>{isBackendOnline ? 'API connected' : 'API disconnected'}</span>
          </div>
        </div>
      </aside>
    </>
  );
}
