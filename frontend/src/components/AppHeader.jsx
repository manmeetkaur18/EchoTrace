import React from 'react';
import { Menu, Upload } from 'lucide-react';

export default function AppHeader({ title, actions, onMenuClick }) {
  return (
    <header className="page-header">
      <div className="page-header-left">
        <button
          className="btn btn-ghost btn-icon hamburger-btn"
          onClick={onMenuClick}
          aria-label="Open sidebar"
        >
          <Menu size={18} />
        </button>
        <h1 className="page-title">{title}</h1>
      </div>
      <div className="page-header-right">
        {actions}
      </div>
    </header>
  );
}
