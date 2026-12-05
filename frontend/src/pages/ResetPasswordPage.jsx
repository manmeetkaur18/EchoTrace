import React, { useState, useEffect } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { Lock, Loader2, AlertCircle, CheckCircle2, ArrowLeft, ShieldCheck, Eye, EyeOff } from 'lucide-react';
import { verifyResetToken, resetPasswordWithToken } from '../api';
import { useToast } from '../contexts/ToastContext';

export default function ResetPasswordPage({ onPasswordReset }) {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const { addToast } = useToast();

  const token = (searchParams.get('token') || '').trim();
  const [checkingToken, setCheckingToken] = useState(true);
  const [tokenValid, setTokenValid] = useState(false);
  const [tokenError, setTokenError] = useState('');

  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [showNewPassword, setShowNewPassword] = useState(false);
  const [showConfirmPassword, setShowConfirmPassword] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');
  const [resetDone, setResetDone] = useState(false);

  useEffect(() => {
    let active = true;
    const validate = async () => {
      if (!token) {
        if (active) {
          setTokenValid(false);
          setTokenError('Password reset token is missing. Please request a new reset link.');
          setCheckingToken(false);
        }
        return;
      }

      setCheckingToken(true);
      setTokenError('');
      try {
        await verifyResetToken(token);
        if (active) {
          setTokenValid(true);
        }
      } catch (err) {
        if (active) {
          setTokenValid(false);
          setTokenError(err.message || 'This password reset link is invalid or has expired.');
        }
      } finally {
        if (active) {
          setCheckingToken(false);
        }
      }
    };

    validate();
    return () => {
      active = false;
    };
  }, [token]);

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (isSubmitting) return;
    setSubmitError('');

    if (!newPassword.trim() || newPassword.length < 8) {
      setSubmitError('Password must be at least 8 characters long.');
      return;
    }
    if (newPassword.length > 128) {
      setSubmitError('Password must not exceed 128 characters.');
      return;
    }
    if (newPassword !== confirmPassword) {
      setSubmitError('Passwords do not match.');
      return;
    }

    setIsSubmitting(true);
    try {
      await resetPasswordWithToken(token, newPassword);
      setResetDone(true);
      onPasswordReset?.();
      addToast('Password updated successfully. Please sign in with your new password.', 'success');
      navigate('/login', { replace: true });
    } catch (err) {
      setSubmitError(err.message || 'Failed to reset password. Please request a new reset link.');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="page-content auth-page-wrap">
      <div className="card animate-fade-up auth-page-card">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)' }}>
          <div
            style={{
              width: 34,
              height: 34,
              borderRadius: 'var(--radius-md)',
              background: 'var(--color-accent-subtle)',
              border: '1px solid var(--color-accent-border)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              color: 'var(--color-accent-fg)',
              flexShrink: 0,
            }}
          >
            <ShieldCheck size={16} />
          </div>
          <div>
            <h2 style={{ fontSize: 'var(--text-lg)', fontWeight: 'var(--weight-semibold)' }}>
              Reset Password
            </h2>
            <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              Choose a strong new password for your EchoTrace account
            </p>
          </div>
        </div>

        {checkingToken ? (
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: 'var(--space-2)', padding: 'var(--space-6)', color: 'var(--color-text-muted)', fontSize: 'var(--text-sm)' }}>
            <Loader2 size={16} style={{ animation: 'spin 1s linear infinite' }} />
            Validating reset link…
          </div>
        ) : !tokenValid ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
            <div className="alert alert-danger" style={{ padding: 'var(--space-4)' }}>
              <AlertCircle size={17} style={{ flexShrink: 0, marginTop: 2 }} />
              <div className="alert-body">
                <p className="alert-title">Invalid or Expired Link</p>
                <p className="alert-message">{tokenError}</p>
              </div>
            </div>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => navigate('/forgot-password')}
              style={{ width: '100%' }}
            >
              Request a New Reset Link
            </button>
          </div>
        ) : resetDone ? (
          <div className="alert alert-info" style={{ padding: 'var(--space-4)' }}>
            <CheckCircle2 size={17} style={{ flexShrink: 0, marginTop: 2, color: 'var(--color-success)' }} />
            <div className="alert-body">
              <p className="alert-title">Password Updated</p>
              <p className="alert-message">Redirecting to login…</p>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <label
                htmlFor="reset-new-password"
                style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 'var(--weight-medium)' }}
              >
                New Password <span style={{ color: 'var(--color-text-muted)' }}>(min 8 chars)</span>
              </label>
              <div style={{ position: 'relative' }}>
                <Lock
                  size={14}
                  style={{
                    position: 'absolute',
                    left: 10,
                    top: '50%',
                    transform: 'translateY(-50%)',
                    color: 'var(--color-text-muted)',
                    pointerEvents: 'none',
                  }}
                />
                <input
                  id="reset-new-password"
                  type={showNewPassword ? 'text' : 'password'}
                  className="input"
                  placeholder="••••••••"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  autoComplete="new-password"
                  style={{ width: '100%', paddingLeft: 32, paddingRight: 40 }}
                  required
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-icon btn-sm"
                  style={{ position: 'absolute', right: 4, top: '50%', transform: 'translateY(-50%)', width: 30, height: 30 }}
                  onClick={() => setShowNewPassword((v) => !v)}
                  aria-label={showNewPassword ? 'Hide password' : 'Show password'}
                >
                  {showNewPassword ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
              </div>
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
              <label
                htmlFor="reset-confirm-password"
                style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', fontWeight: 'var(--weight-medium)' }}
              >
                Confirm New Password
              </label>
              <div style={{ position: 'relative' }}>
                <Lock
                  size={14}
                  style={{
                    position: 'absolute',
                    left: 10,
                    top: '50%',
                    transform: 'translateY(-50%)',
                    color: 'var(--color-text-muted)',
                    pointerEvents: 'none',
                  }}
                />
                <input
                  id="reset-confirm-password"
                  type={showConfirmPassword ? 'text' : 'password'}
                  className="input"
                  placeholder="••••••••"
                  value={confirmPassword}
                  onChange={(e) => setConfirmPassword(e.target.value)}
                  autoComplete="new-password"
                  style={{ width: '100%', paddingLeft: 32, paddingRight: 40 }}
                  required
                />
                <button
                  type="button"
                  className="btn btn-ghost btn-icon btn-sm"
                  style={{ position: 'absolute', right: 4, top: '50%', transform: 'translateY(-50%)', width: 30, height: 30 }}
                  onClick={() => setShowConfirmPassword((v) => !v)}
                  aria-label={showConfirmPassword ? 'Hide confirmation password' : 'Show confirmation password'}
                >
                  {showConfirmPassword ? <EyeOff size={14} /> : <Eye size={14} />}
                </button>
              </div>
            </div>

            {submitError && (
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
                <span>{submitError}</span>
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
                  Updating Password…
                </>
              ) : (
                'Update Password'
              )}
            </button>
          </form>
        )}

        <div className="auth-page-footer">
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => navigate('/login')}
          >
            <ArrowLeft size={13} /> Back to Login
          </button>
        </div>
      </div>
    </div>
  );
}
