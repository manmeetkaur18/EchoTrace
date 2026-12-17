import React from 'react';
import { BookOpen, FileText, Globe, ExternalLink, AlertTriangle, Code } from 'lucide-react';

const CATEGORY_META = {
  book: { label: 'Book', icon: BookOpen, badgeClass: 'badge-accent' },
  paper: { label: 'Research Paper', icon: FileText, badgeClass: 'badge-ready' },
  documentation: { label: 'Official Docs', icon: Code, badgeClass: 'badge-info' },
  educational: { label: 'Educational Resource', icon: Globe, badgeClass: 'badge-neutral' },
};

export default function StudyReferencesPanel({ references }) {
  if (!references || references.status === 'not_requested') return null;

  const items = Array.isArray(references.items) ? references.items : [];

  return (
    <div className="study-references-card" aria-label="Verified Academic References">
      <div className="study-references-header">
        <span className="study-references-title">
          <BookOpen size={14} color="var(--color-accent-fg)" />
          References &amp; Academic Sources
        </span>
        {references.topic && (
          <span style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>
            Topic: {references.topic}
          </span>
        )}
      </div>

      {references.status === 'unavailable' || items.length === 0 ? (
        <div className="alert alert-warning" style={{ marginTop: 'var(--space-2)' }}>
          <AlertTriangle size={15} style={{ flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-message">
              {references.message ||
                'External academic reference lookup is currently unavailable. EchoTrace did not fabricate unverified papers, DOIs, or links.'}
            </p>
          </div>
        </div>
      ) : (
        <div className="study-references-list">
          {items.map((ref, idx) => {
            const meta = CATEGORY_META[ref.category] || CATEGORY_META.educational;
            const Icon = meta.icon;
            return (
              <div key={`${ref.url}-${idx}`} className="study-reference-item">
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                  <span className={`badge ${meta.badgeClass}`} style={{ fontSize: '11px', padding: '2px 8px' }}>
                    <Icon size={11} />
                    {meta.label}
                  </span>
                  {ref.year && (
                    <span style={{ fontSize: '11px', color: 'var(--color-text-muted)' }}>{ref.year}</span>
                  )}
                </div>

                <a
                  href={ref.url}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="study-reference-link"
                >
                  <span>{ref.title}</span>
                  <ExternalLink size={12} style={{ flexShrink: 0 }} />
                </a>

                <div className="study-reference-meta">
                  {ref.authors && <span>{ref.authors}</span>}
                  {ref.authors && ref.publisher && <span>·</span>}
                  {ref.publisher && <span>{ref.publisher}</span>}
                  {ref.doi && (
                    <>
                      <span>·</span>
                      <span>DOI: {ref.doi}</span>
                    </>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
