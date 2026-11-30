import React, { useState } from 'react';
import {
  Settings,
  Server,
  Activity,
  CheckCircle,
  XCircle,
  RefreshCw,
  Cpu,
  Keyboard,
  Info,
  ShieldCheck
} from 'lucide-react';
import { checkBackendHealth, API_BASE_URL } from '../api';
import { useToast } from '../contexts/ToastContext';

export default function SettingsPage({ isBackendOnline, onRefreshHealth }) {
  const [isChecking, setIsChecking] = useState(false);
  const [lastChecked, setLastChecked] = useState(new Date().toLocaleTimeString());
  const { addToast } = useToast();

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
      {/* Backend Connection Status */}
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 'var(--space-4)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
            <div style={{
              width: 34,
              height: 34,
              borderRadius: 'var(--radius-md)',
              background: isBackendOnline ? 'var(--color-success-subtle)' : 'var(--color-danger-subtle)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: isBackendOnline ? 'var(--color-success)' : 'var(--color-danger)'
            }}>
              <Server size={18} />
            </div>
            <div>
              <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                Backend Connectivity
              </h3>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                Real-time API connection and health monitoring
              </p>
            </div>
          </div>

          <button className="btn btn-secondary btn-sm" onClick={handleManualCheck} disabled={isChecking}>
            <RefreshCw size={13} style={isChecking ? { animation: 'spin 1s linear infinite' } : {}} />
            Check Connection
          </button>
        </div>

        <div style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))',
          gap: 'var(--space-3)',
          background: 'var(--color-bg-elevated)',
          padding: 'var(--space-4)',
          borderRadius: 'var(--radius-lg)',
          border: '1px solid var(--color-border-subtle)'
        }}>
          <div>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Status</span>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginTop: 4 }}>
              {isBackendOnline ? (
                <>
                  <CheckCircle size={15} color="var(--color-success)" />
                  <span style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-medium)', color: 'var(--color-success)' }}>
                    Healthy & Reachable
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
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Resolved API URL</span>
            <p className="font-mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-primary)', marginTop: 4 }}>
              {API_BASE_URL || 'Same-origin (Vite Proxy → :8000)'}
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

      {/* System Architecture & Engine Details */}
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-4)' }}>
          <div style={{
            width: 34,
            height: 34,
            borderRadius: 'var(--radius-md)',
            background: 'var(--color-bg-overlay)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'var(--color-text-secondary)'
          }}>
            <Cpu size={18} />
          </div>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Architecture & Engine
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Underlying multimedia processing and retrieval stack
            </p>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--color-border-subtle)', fontSize: 'var(--text-sm)' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Audio Processing & Demuxing</span>
            <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>FFmpeg + pydub</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--color-border-subtle)', fontSize: 'var(--text-sm)' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Speech Transcription</span>
            <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>Groq Whisper (whisper-large-v3)</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--color-border-subtle)', fontSize: 'var(--text-sm)' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Vector Store & Search</span>
            <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>ChromaDB (Cosine Similarity)</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--color-border-subtle)', fontSize: 'var(--text-sm)' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Metadata Registry</span>
            <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>SQLite (Persistent)</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', borderBottom: '1px solid var(--color-border-subtle)', fontSize: 'var(--text-sm)' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>RAG Answer Generation</span>
            <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>Evidence-grounded synthesis with citations</span>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '8px 0', fontSize: 'var(--text-sm)' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Media Streaming</span>
            <span style={{ fontWeight: 'var(--weight-medium)', color: 'var(--color-text-primary)' }}>HTTP Range 206 Partial Content</span>
          </div>
        </div>
      </div>

      {/* Keyboard Shortcuts Reference */}
      <div className="card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-4)' }}>
          <div style={{
            width: 34,
            height: 34,
            borderRadius: 'var(--radius-md)',
            background: 'var(--color-bg-overlay)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'var(--color-text-secondary)'
          }}>
            <Keyboard size={18} />
          </div>
          <div>
            <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
              Keyboard Shortcuts
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Quick navigation and player shortcuts
            </p>
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 'var(--text-sm)', padding: '6px 0' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Submit AI Question</span>
            <kbd style={{ background: 'var(--color-bg-input)', border: '1px solid var(--color-border-default)', padding: '2px 8px', borderRadius: 'var(--radius-sm)', fontSize: '11px', fontFamily: 'var(--font-mono)' }}>Enter</kbd>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 'var(--text-sm)', padding: '6px 0' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Multi-line in question box</span>
            <kbd style={{ background: 'var(--color-bg-input)', border: '1px solid var(--color-border-default)', padding: '2px 8px', borderRadius: 'var(--radius-sm)', fontSize: '11px', fontFamily: 'var(--font-mono)' }}>Shift + Enter</kbd>
          </div>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 'var(--text-sm)', padding: '6px 0' }}>
            <span style={{ color: 'var(--color-text-secondary)' }}>Seek to segment timestamp</span>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>Click timestamp pill or transcript row</span>
          </div>
        </div>
      </div>

      {/* Security & Data Privacy Notice */}
      <div className="card card-sm" style={{ border: '1px solid var(--color-border-subtle)', background: 'var(--color-bg-surface)' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)' }}>
          <ShieldCheck size={16} color="var(--color-success)" />
          <h4 style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
            Local Storage & Data Privacy
          </h4>
        </div>
        <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
          All audio, video files, SQLite registries, and ChromaDB vector embeddings remain inside your local workspace. EchoTrace never exposes API keys or internal filesystem credentials to client-side code.
        </p>
      </div>
    </div>
  );
}
