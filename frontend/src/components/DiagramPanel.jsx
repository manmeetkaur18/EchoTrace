import React, { useEffect, useId, useMemo, useState } from 'react';
import mermaid from 'mermaid';
import { ZoomIn, ZoomOut, RotateCcw, Maximize2, Minimize2, Copy, Check, GitBranch, Code2 } from 'lucide-react';

const SAFE_SVG_TAGS = new Set([
  'svg', 'g', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon',
  'path', 'text', 'tspan', 'defs', 'marker', 'lineargradient', 'radialgradient',
  'stop', 'title', 'desc', 'style',
]);

/**
 * Client-side defense-in-depth SVG sanitizer for both LLM-supplied SVG schematics
 * and Mermaid-generated SVGs before mounting in the DOM.
 */
function sanitizeSvgXml(rawSvg, allowStyleTag = false) {
  if (!rawSvg || typeof rawSvg !== 'string') return '';
  try {
    const parser = new DOMParser();
    const doc = parser.parseFromString(rawSvg, 'image/svg+xml');
    if (doc.querySelector('parsererror')) return '';
    const svg = doc.documentElement;
    if (!svg || svg.tagName.toLowerCase() !== 'svg') return '';

    const walk = (node) => {
      const children = Array.from(node.children || []);
      for (const child of children) {
        const tag = child.tagName.toLowerCase();
        if (!SAFE_SVG_TAGS.has(tag) || (tag === 'style' && !allowStyleTag)) {
          child.remove();
          continue;
        }
        for (const attr of Array.from(child.attributes || [])) {
          const name = attr.name.toLowerCase();
          const val = (attr.value || '').toLowerCase();
          if (name.startsWith('on') || val.includes('javascript:')) {
            child.removeAttribute(attr.name);
          }
        }
        walk(child);
      }
    };

    for (const attr of Array.from(svg.attributes || [])) {
      const name = attr.name.toLowerCase();
      const val = (attr.value || '').toLowerCase();
      if (name.startsWith('on') || val.includes('javascript:')) {
        svg.removeAttribute(attr.name);
      }
    }
    walk(svg);

    svg.style.maxWidth = '100%';
    svg.style.height = 'auto';
    return new XMLSerializer().serializeToString(svg);
  } catch (_) {
    return '';
  }
}

export default function DiagramPanel({ diagram }) {
  const reactId = useId().replace(/:/g, '_');
  const [renderedSvg, setRenderedSvg] = useState('');
  const [renderError, setRenderError] = useState('');
  const [zoom, setZoom] = useState(1);
  const [expanded, setExpanded] = useState(false);
  const [copied, setCopied] = useState(false);
  const [showSource, setShowSource] = useState(false);

  const hasDiagram = Boolean(diagram && diagram.type && diagram.type !== 'none' && diagram.code);
  const safeStaticSvg = useMemo(() => {
    if (!hasDiagram || diagram.type !== 'svg') return '';
    return sanitizeSvgXml(diagram.code, false);
  }, [hasDiagram, diagram]);

  useEffect(() => {
    let cancelled = false;
    setRenderError('');
    setZoom(1);

    if (!hasDiagram) {
      setRenderedSvg('');
      return;
    }

    if (diagram.type === 'svg') {
      if (!safeStaticSvg) {
        setRenderError('Diagram SVG could not be parsed cleanly.');
      }
      setRenderedSvg(safeStaticSvg);
      return;
    }

    if (diagram.type === 'mermaid') {
      const isLight = typeof document !== 'undefined' && document.documentElement.dataset.theme === 'light';
      try {
        mermaid.initialize({
          startOnLoad: false,
          securityLevel: 'strict',
          theme: 'base',
          themeVariables: isLight
            ? {
                primaryColor: '#eef2ff',
                primaryTextColor: '#0f172a',
                primaryBorderColor: '#6366f1',
                lineColor: '#4f46e5',
                secondaryColor: '#f8fafc',
                tertiaryColor: '#f1f5f9',
                fontFamily: 'Inter, system-ui, sans-serif',
              }
            : {
                primaryColor: '#1e1b4b',
                primaryTextColor: '#fafafa',
                primaryBorderColor: '#818cf8',
                lineColor: '#818cf8',
                secondaryColor: '#18181b',
                tertiaryColor: '#27272a',
                background: '#111113',
                mainBkg: '#1e1b4b',
                nodeBorder: '#818cf8',
                clusterBkg: '#18181b',
                clusterBorder: '#3f3f46',
                edgeLabelBackground: '#18181b',
                fontFamily: 'Inter, system-ui, sans-serif',
              },
        });

        const renderId = `echotrace_mermaid_${reactId}_${Date.now()}`;
        mermaid
          .render(renderId, diagram.code)
          .then(({ svg }) => {
            if (cancelled) return;
            const clean = sanitizeSvgXml(svg, true);
            if (!clean) {
              setRenderError('Mermaid rendered invalid SVG output.');
              setRenderedSvg('');
            } else {
              setRenderedSvg(clean);
            }
          })
          .catch((err) => {
            if (cancelled) return;
            setRenderError(err?.message || 'Unable to render Mermaid flowchart cleanly.');
            setRenderedSvg('');
          });
      } catch (err) {
        if (!cancelled) {
          setRenderError(err?.message || 'Mermaid diagram initialization failed.');
          setRenderedSvg('');
        }
      }
    }

    return () => {
      cancelled = true;
    };
  }, [hasDiagram, diagram, safeStaticSvg, reactId]);

  if (!hasDiagram) return null;

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(diagram.code || '');
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch (_) {}
  };

  const renderDiagramSurface = (inModal = false) => (
    <div
      className="study-diagram-viewport"
      style={{ maxHeight: inModal ? '72vh' : '420px' }}
    >
      {renderedSvg && !showSource ? (
        <div
          className="study-diagram-canvas"
          style={{
            transform: `scale(${zoom})`,
            transformOrigin: 'top center',
          }}
          dangerouslySetInnerHTML={{ __html: renderedSvg }}
        />
      ) : (
        <div className="study-diagram-fallback">
          {renderError && (
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-warning)', marginBottom: 'var(--space-2)' }}>
              Diagram preview note: {renderError} Showing diagram source below.
            </p>
          )}
          <pre className="study-diagram-code">
            <code>{diagram.code}</code>
          </pre>
        </div>
      )}
    </div>
  );

  return (
    <>
      <div className="card card-sm study-diagram-card">
        <div className="study-diagram-header">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <span className="study-diagram-badge">
              <GitBranch size={12} />
              {diagram.type === 'mermaid' ? 'Mermaid Diagram' : 'Visual Diagram'}
            </span>
            {diagram.title && (
              <span className="truncate" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                {diagram.title}
              </span>
            )}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={() => setZoom((z) => Math.max(0.6, +(z - 0.15).toFixed(2)))}
              title="Zoom out"
              aria-label="Zoom out diagram"
            >
              <ZoomOut size={13} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={() => setZoom(1)}
              title="Reset zoom"
              aria-label="Reset diagram zoom"
            >
              <RotateCcw size={13} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={() => setZoom((z) => Math.min(2, +(z + 0.15).toFixed(2)))}
              title="Zoom in"
              aria-label="Zoom in diagram"
            >
              <ZoomIn size={13} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={() => setShowSource((v) => !v)}
              title={showSource ? 'Show visual diagram' : 'View diagram code'}
              aria-label="Toggle diagram source code"
            >
              <Code2 size={13} />
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={handleCopy}
              title="Copy diagram code"
              aria-label="Copy diagram code"
            >
              {copied ? <Check size={13} color="var(--color-success)" /> : <Copy size={13} />}
            </button>
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              onClick={() => setExpanded(true)}
              title="Expand diagram"
              aria-label="Expand diagram fullscreen"
            >
              <Maximize2 size={13} />
            </button>
          </div>
        </div>

        {renderDiagramSurface(false)}

        {diagram.caption && (
          <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)', marginTop: 'var(--space-2)' }}>
            {diagram.caption}
          </p>
        )}
      </div>

      {expanded && (
        <div
          className="modal-backdrop"
          role="dialog"
          aria-modal="true"
          aria-label={diagram.title || 'Expanded Diagram'}
          onClick={() => setExpanded(false)}
        >
          <div
            className="modal-card"
            style={{ maxWidth: 'min(960px, 95vw)', width: '100%' }}
            onClick={(e) => e.stopPropagation()}
          >
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-3)' }}>
              <span style={{ fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                {diagram.title || 'Diagram View'}
              </span>
              <button type="button" className="btn btn-ghost btn-sm" onClick={() => setExpanded(false)}>
                <Minimize2 size={14} /> Close
              </button>
            </div>
            {renderDiagramSurface(true)}
            {diagram.caption && (
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginTop: 'var(--space-3)' }}>
                {diagram.caption}
              </p>
            )}
          </div>
        </div>
      )}
    </>
  );
}
