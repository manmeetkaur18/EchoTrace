import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Server,
  CheckCircle,
  XCircle,
  RefreshCw,
  Cpu,
  ShieldAlert,
  ArrowLeft,
} from 'lucide-react';
import { checkBackendHealth, API_BASE_URL } from '../api';
import { useToast } from '../contexts/ToastContext';

/**
 * Developer-only Diagnostics page moved out of normal user Settings.
 * In production builds (!import.meta.env.DEV), access is restricted because
 * user accounts do not carry an administrator role flag.
 */
export default function DiagnosticsPage({ isBackendOnline, onRefreshHealth }) {
  const navigate = useNavigate();
  const { addToast } = useToast();
  const [isChecking, setIsChecking] = useState(false);
  const [lastChecked, setLastChecked] = useState(new Date().toLocaleTimeString());

  if (!import.meta.env.DEV) {
    return (
      <div className="page-content" style={{ maxWidth: 620 }}>
        <div className="card" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div
              style={{
                width: 36,
                height: 36,
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-warning-subtle)',
                color: 'var(--color-warning)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              <ShieldAlert size={18} />
            </div>
            <div>
              <h2 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)' }}>
                Developer Diagnostics Restricted
              </h2>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                System diagnostics are available only in local development environments.
              </p>
            </div>
          </div>
          <div>
            <button type="button" className="btn btn-secondary btn-sm" onClick={() => navigate('/settings')}>
              <ArrowLeft size={13} /> Back to Settings
            </button>
          </div>
        </div>
      </div>
    );
  }

  const handleManualCheck = async () => {
    setIsChecking(true);
    try {
      const ok = await checkBackendHealth();
      onRefreshHealth?.(ok);
      setLastChecked(new Date().toLocaleTimeString());
      if (ok) {
        addToast('Backend connection healthy.', 'success');
      } else {
        addToast('Backend server is unreachable.', 'error');
      }
    } finally {
      setIsChecking(false);
    }
  };

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)', maxWidth: 840 }}>
      <div className="alert alert-info">
        <Cpu size={16} style={{ flexShrink: 0, marginTop: 2 }} />
        <div className="alert-body">
          <p className="alert-title">Developer Diagnostics (Local Dev Only)</p>
          <p className="alert-message">
            This view is separated from user Settings and disabled in production builds until admin roles are configured.
          </p>
        </div>
      </div>

      {/* Backend Connectivity */}
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-4)', flexWrap: 'wrap', gap: 'var(--space-3)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div
              style={{
                width: 34,
                height: 34,
                borderRadius: 'var(--radius-md)',
                background: isBackendOnline ? 'var(--color-success-subtle)' : 'var(--color-danger-subtle)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: isBackendOnline ? 'var(--color-success)' : 'var(--color-danger)',
              }}
            >
              <Server size={18} />
            </div>
            <div>
              <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                Backend Connectivity
              </h3>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                Real-time API connection and health verification
              </p>
            </div>
          </div>

          <button className="btn btn-secondary btn-sm" onClick={handleManualCheck} disabled={isChecking}>
            <RefreshCw size={13} style={isChecking ? { animation: 'spin 1s linear infinite' } : {}} />
            Check Connection
          </button>
        </div>

        <div
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
            gap: 'var(--space-3)',
            background: 'var(--color-bg-elevated)',
            padding: 'var(--space-4)',
            borderRadius: 'var(--radius-lg)',
            border: '1px solid var(--color-border-subtle)',
          }}
        >
          <div>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Status</span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginTop: 4 }}>
              {isBackendOnline ? (
                <>
                  <CheckCircle size={15} color="var(--color-success)" />
                  <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-success)' }}>
                    Healthy &amp; Reachable
                  </span>
                </>
              ) : (
                <>
                  <XCircle size={15} color="var(--color-danger)" />
                  <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-danger)' }}>
                    Disconnected (Port 8000)
                  </span>
                </>
              )}
            </div>
          </div>

          <div>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Resolved API Target</span>
            <p className="font-mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-primary)', marginTop: 4 }}>
              {API_BASE_URL || 'Same-origin (Vite Proxy -> :8000)'}
            </p>
          </div>

          <div>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Last Verified</span>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', marginTop: 4 }}>
              {lastChecked}
            </p>
          </div>
        </div>
      </div>

      {/* System Architecture Overview */}
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-4)' }}>
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 'var(--radius-md)',
              background: 'var(--color-bg-overlay)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--color-text-secondary)',
            }}
          >
            <Cpu size={18} />
          </div>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Internal Processing Stack
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Runtime components used by the local server
            </p>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          {[
            ['Audio Processing & Demuxing', 'FFmpeg + pydub'],
            ['Speech Transcription', 'Groq Whisper (whisper-large-v3)'],
            ['Vector Store & Search', 'ChromaDB (Cosine Similarity)'],
            ['Metadata Registry', 'SQLite (Persistent)'],
            ['RAG Answer Generation', 'Evidence-grounded synthesis with citations'],
            ['Media Streaming', 'HTTP Range 206 Partial Content'],
          ].map(([label, val], idx, arr) => (
            <div
              key={label}
              style={{
                display: 'flex',
                justifyContent: 'space-between',
                alignItems: 'center',
                gap: 'var(--space-3)',
                padding: '8px 0',
                borderBottom: idx === arr.length - 1 ? 'none' : '1px solid var(--color-border-subtle)',
                fontSize: 'var(--text-sm)',
              }}
            >
              <span style={{ color: 'var(--color-text-secondary)' }}>{label}</span>
              <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>{val}</span>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
