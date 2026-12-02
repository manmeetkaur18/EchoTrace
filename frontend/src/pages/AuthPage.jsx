import React, { useEffect } from 'react';
import { useNavigate, useLocation } from 'react-router-dom';
import { ArrowLeft, ShieldCheck } from 'lucide-react';
import { AuthForm } from '../components/AuthDialog';

export default function AuthPage({ mode = 'login', user, onAuthSuccess }) {
  const navigate = useNavigate();
  const location = useLocation();
  const promptMessage = location.state?.promptMessage || '';
  const redirectAfter = location.state?.from || '/';

  useEffect(() => {
    if (user) {
      navigate(redirectAfter, { replace: true });
    }
  }, [user, navigate, redirectAfter]);

  return (
    <div
      className="page-content"
      style={{
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        minHeight: '100%',
        padding: 'var(--space-6)',
      }}
    >
      <div
        className="card animate-fade-up"
        style={{
          width: '100%',
          maxWidth: 440,
          padding: 'var(--space-6)',
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-5)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
            <div
              style={{
                width: 32,
                height: 32,
                borderRadius: 'var(--radius-md)',
                background: 'var(--color-accent-subtle)',
                border: '1px solid var(--color-accent-border)',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                color: 'var(--color-accent-fg)',
              }}
            >
              <ShieldCheck size={16} />
            </div>
            <div>
              <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)' }}>
                {mode === 'signup' ? 'Create your EchoTrace account' : 'Sign in to EchoTrace'}
              </h2>
              <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
                Private recordings, transcripts, and Q&amp;A history
              </p>
            </div>
          </div>
        </div>

        <AuthForm
          initialMode={mode}
          promptMessage={promptMessage}
          onSwitchMode={(nextMode) => navigate(nextMode === 'signup' ? '/signup' : '/login', { replace: true, state: location.state })}
          onSuccess={(authedUser) => {
            onAuthSuccess?.(authedUser, location.state?.pendingUpload === true);
            navigate(redirectAfter, { replace: true });
          }}
        />

        <div style={{ borderTop: '1px solid var(--color-border-subtle)', paddingTop: 'var(--space-3)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => navigate('/')}
          >
            <ArrowLeft size={13} /> Back to Public Dashboard
          </button>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
            Public exploration requires no account
          </span>
        </div>
      </div>
    </div>
  );
}
