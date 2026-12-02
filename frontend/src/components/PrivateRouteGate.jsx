import React from 'react';
import { useNavigate } from 'react-router-dom';
import { Lock, LogIn, UserPlus, ArrowLeft } from 'lucide-react';

export default function PrivateRouteGate({
  title = 'Authentication Required',
  message = 'Sign in to access your personal recordings, transcripts, and AI Q&A history.',
  onOpenLogin,
  onOpenSignup,
}) {
  const navigate = useNavigate();

  return (
    <div
      className="page-content"
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        minHeight: '100%',
      }}
    >
      <div
        className="card animate-fade-up"
        style={{
          maxWidth: 460,
          width: '100%',
          padding: 'var(--space-6)',
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          textAlign: 'center',
          gap: 'var(--space-4)',
        }}
      >
        <div
          style={{
            width: 44,
            height: 44,
            borderRadius: 'var(--radius-full)',
            background: 'var(--color-accent-subtle)',
            border: '1px solid var(--color-accent-border)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            color: 'var(--color-accent-fg)',
          }}
        >
          <Lock size={20} />
        </div>

        <div>
          <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)', marginBottom: 'var(--space-2)' }}>
            {title}
          </h2>
          <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
            {message}
          </p>
        </div>

        <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', justifyContent: 'center' }}>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => (onOpenLogin ? onOpenLogin() : navigate('/login'))}
          >
            <LogIn size={14} /> Login
          </button>
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => (onOpenSignup ? onOpenSignup() : navigate('/signup'))}
          >
            <UserPlus size={14} /> Sign Up
          </button>
        </div>

        <button
          type="button"
          className="btn btn-ghost btn-sm"
          onClick={() => navigate('/')}
        >
          <ArrowLeft size={12} /> Back to Public Dashboard
        </button>
      </div>
    </div>
  );
}
