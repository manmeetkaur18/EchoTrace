import React from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import {
  LayoutDashboard,
  FolderOpen,
  Search,
  Settings,
  Zap,
  X,
} from 'lucide-react';

const NAV_ITEMS = [
  { to: '/',           label: 'Overview',     icon: LayoutDashboard, end: true },
  { to: '/recordings', label: 'My Recordings', icon: FolderOpen },
  { to: '/search',     label: 'Search',        icon: Search },
  { to: '/settings',   label: 'Settings',      icon: Settings },
];

export default function AppSidebar({ isBackendOnline, recordingsCount, sidebarOpen, setSidebarOpen }) {
  return (
    <>
      {/* Mobile overlay */}
      <div
        className={`sidebar-overlay ${sidebarOpen ? 'visible' : ''}`}
        onClick={() => setSidebarOpen(false)}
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
          {/* Mobile close */}
          <button
            className="btn btn-ghost btn-icon btn-sm hamburger-btn"
            style={{ marginLeft: 'auto', display: 'flex' }}
            onClick={() => setSidebarOpen(false)}
            aria-label="Close sidebar"
          >
            <X size={16} />
          </button>
        </div>

        {/* Navigation */}
        <nav className="sidebar-nav" aria-label="Application navigation">
          <span className="sidebar-nav-label">Navigation</span>

          {NAV_ITEMS.map(({ to, label, icon: Icon, end }) => (
            <NavLink
              key={to}
              to={to}
              end={end}
              className={({ isActive }) => `sidebar-nav-item${isActive ? ' active' : ''}`}
              onClick={() => setSidebarOpen(false)}
            >
              <Icon size={15} className="nav-icon" />
              <span>{label}</span>
              {label === 'My Recordings' && recordingsCount > 0 && (
                <span className="nav-badge">{recordingsCount}</span>
              )}
            </NavLink>
          ))}
        </nav>

        {/* Footer — connection status */}
        <div className="sidebar-footer">
          <div className="sidebar-status">
            <span className={`status-dot ${isBackendOnline ? 'online' : 'offline'}`} />
            <span>{isBackendOnline ? 'API connected' : 'API disconnected'}</span>
          </div>
        </div>
      </aside>
    </>
  );
}
