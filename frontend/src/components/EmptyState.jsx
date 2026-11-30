import React from 'react';

/**
 * EmptyState — Reusable empty state component with icon, title, description, and optional CTA.
 */
export default function EmptyState({ icon, title, description, children }) {
  return (
    <div className="empty-state animate-fade-up">
      {icon && (
        <div className="empty-state-icon">
          {icon}
        </div>
      )}
      {title && <p className="empty-state-title">{title}</p>}
      {description && <p className="empty-state-description">{description}</p>}
      {children && <div style={{ marginTop: 'var(--space-2)' }}>{children}</div>}
    </div>
  );
}
