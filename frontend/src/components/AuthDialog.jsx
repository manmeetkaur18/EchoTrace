import React, { useState, useEffect } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { X, Lock, Mail, User, Loader2, AlertCircle, Eye, EyeOff } from 'lucide-react';
import { loginAccount, signupAccount } from '../api';

export function AuthForm({
  initialMode = 'login',
  promptMessage = '',
  onSuccess,
  onSwitchMode,
  onForgotPassword,
}) {
  const navigate = useNavigate();
  const [mode, setMode] = useState(initialMode);
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    setMode(initialMode);
    setError('');
  }, [initialMode]);

  const handleModeChange = (nextMode) => {
    setMode(nextMode);
    setError('');
    onSwitchMode?.(nextMode);
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isSubmitting) return;
    setError('');

    const trimmedEmail = email.trim();
    if (!trimmedEmail) {
      setError('Please enter your email address.');
      return;
    }
    if (mode === 'signup') {
      if (name.trim().length < 2) {
        setError('Please enter your full name (at least 2 characters).');
        return;
      }
      if (password.length < 8) {
        setError('Password must be at least 8 characters long.');
        return;
      }
    } else if (!password) {
      setError('Please enter your password.');
      return;
    }

    setIsSubmitting(true);
    try {
      const session =
        mode === 'signup'
          ? await signupAccount({ name: name.trim(), email: trimmedEmail, password })
          : await loginAccount({ email: trimmedEmail, password });
      onSuccess?.(session.user);
    } catch (err) {
      setError(err.message || 'Authentication failed. Please try again.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      {promptMessage && (
        <div className="alert alert-info" style={{ padding: 'var(--space-3)' }}>
          <Lock size={15} style={{ flexShrink: 0, marginTop: 2 }} />
          <div className="alert-body">
            <p className="alert-title" style={{ fontSize: 'var(--text-xs)' }}>
              {promptMessage}
            </p>
          </div>
        </div>
      )}

      {/* Mode Switcher */}
      <div
        role="tablist"
        aria-label="Authentication mode"
        style={{
          display: 'grid',
          gridTemplateColumns: '1fr 1fr',
          gap: '4px',
          background: 'var(--color-bg-base)',
          padding: '4px',
          borderRadius: 'var(--radius-lg)',
          border: '1px solid var(--color-border-subtle)',
        }}
      >
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'login'}
          className={`btn btn-sm ${mode === 'login' ? 'btn-primary' : 'btn-ghost'}`}
          onClick={() => handleModeChange('login')}
        >
          Login
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === 'signup'}
          className={`btn btn-sm ${mode === 'signup' ? 'btn-primary' : 'btn-ghost'}`}
          onClick={() => handleModeChange('signup')}
        >
          Sign Up
        </button>
      </div>

      <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        {mode === 'signup' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <label htmlFor="auth-name" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 'var(--weight-medium)' }}>
              Full Name
            </label>
            <div style={{ position: 'relative' }}>
              <User size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-muted)' }} />
              <input
                id="auth-name"
                type="text"
                className="input"
                placeholder="Alex Morgan"
                value={name}
                onChange={(e) => setName(e.target.value)}
                autoComplete="name"
                style={{ width: '100%', paddingLeft: 32 }}
                required
              />
            </div>
          </div>
        )}

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <label htmlFor="auth-email" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 'var(--weight-medium)' }}>
            Email
          </label>
          <div style={{ position: 'relative' }}>
            <Mail size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-muted)' }} />
            <input
              id="auth-email"
              type="email"
              className="input"
              placeholder="you@example.com"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              autoComplete="email"
              style={{ width: '100%', paddingLeft: 32 }}
              required
            />
          </div>
        </div>

        <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 'var(--space-2)' }}>
            <label htmlFor="auth-password" style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 'var(--weight-medium)' }}>
              Password {mode === 'signup' && <span style={{ color: 'var(--color-text-muted)' }}>(min 8 chars)</span>}
            </label>
            {mode === 'login' && (
              <Link
                to="/forgot-password"
                onClick={(e) => {
                  if (onForgotPassword) {
                    e.preventDefault();
                    onForgotPassword();
                    navigate('/forgot-password');
                  }
                }}
                style={{
                  fontSize: 'var(--text-xs)',
                  color: 'var(--color-accent-fg)',
                  textDecoration: 'none',
                  fontWeight: 'var(--weight-medium)',
                }}
              >
                Forgot Password?
              </Link>
            )}
          </div>
          <div style={{ position: 'relative' }}>
            <Lock size={14} style={{ position: 'absolute', left: 10, top: '50%', transform: 'translateY(-50%)', color: 'var(--color-text-muted)', pointerEvents: 'none' }} />
            <input
              id="auth-password"
              type={showPassword ? 'text' : 'password'}
              className="input"
              placeholder="••••••••"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
              style={{ width: '100%', paddingLeft: 32, paddingRight: 40 }}
              required
            />
            <button
              type="button"
              className="btn btn-ghost btn-icon btn-sm"
              style={{ position: 'absolute', right: 4, top: '50%', transform: 'translateY(-50%)', width: 30, height: 30 }}
              onClick={() => setShowPassword((v) => !v)}
              aria-label={showPassword ? 'Hide password' : 'Show password'}
            >
              {showPassword ? <EyeOff size={14} /> : <Eye size={14} />}
            </button>
          </div>
        </div>

        {error && (
          <div
            role="alert"
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 'var(--space-2)',
              padding: 'var(--space-2) var(--space-3)',
              borderRadius: 'var(--radius-md)',
              background: 'var(--color-danger-subtle)',
              border: '1px solid var(--color-danger-border)',
              color: 'var(--color-danger)',
              fontSize: 'var(--text-xs)',
            }}
          >
            <AlertCircle size={14} style={{ flexShrink: 0 }} />
            <span>{error}</span>
          </div>
        )}

        <button
          type="submit"
          className="btn btn-primary"
          disabled={isSubmitting}
          style={{ width: '100%', marginTop: 'var(--space-1)' }}
        >
          {isSubmitting ? (
            <>
              <Loader2 size={14} style={{ animation: 'spin 1s linear infinite' }} />
              {mode === 'signup' ? 'Creating account…' : 'Signing in…'}
            </>
          ) : mode === 'signup' ? (
            'Create Account'
          ) : (
            'Sign In'
          )}
        </button>
      </form>
    </div>
  );
}

export default function AuthDialog({
  open,
  initialMode = 'login',
  promptMessage = 'Sign in to upload and analyze your videos.',
  onClose,
  onSuccess,
}) {
  if (!open) return null;

  return (
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="auth-dialog-title"
      style={{
        position: 'fixed',
        inset: 0,
        background: 'rgba(0, 0, 0, 0.72)',
        backdropFilter: 'blur(4px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 'var(--space-4)',
        zIndex: 1000,
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose?.();
      }}
    >
      <div
        className="card animate-fade-up"
        style={{
          width: '100%',
          maxWidth: 420,
          padding: 'var(--space-6)',
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-4)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <div>
            <h3 id="auth-dialog-title" style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)' }}>
              Welcome to EchoTrace
            </h3>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Access your personal media workspace
            </p>
          </div>
          <button
            type="button"
            className="btn btn-ghost btn-icon btn-sm"
            onClick={onClose}
            aria-label="Close authentication dialog"
          >
            <X size={16} />
          </button>
        </div>

        <AuthForm
          initialMode={initialMode}
          promptMessage={promptMessage}
          onSuccess={(user) => onSuccess?.(user)}
          onForgotPassword={() => onClose?.()}
        />
      </div>
    </div>
  );
}
