import React, { createContext, useContext, useState, useCallback } from 'react';
import { CheckCircle, XCircle, AlertTriangle, Info, X } from 'lucide-react';

const ToastContext = createContext(null);

export function ToastProvider({ children }) {
  const [toasts, setToasts] = useState([]);

  const addToast = useCallback((message, type = 'info', duration = 4000) => {
    const id = Date.now() + Math.random();
    setToasts(prev => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts(prev => prev.filter(t => t.id !== id));
    }, duration);
  }, []);

  const removeToast = useCallback((id) => {
    setToasts(prev => prev.filter(t => t.id !== id));
  }, []);

  return (
    <ToastContext.Provider value={{ addToast }}>
      {children}
      <div className="toast-container" role="region" aria-label="Notifications">
        {toasts.map(toast => (
          <Toast key={toast.id} toast={toast} onRemove={removeToast} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error('useToast must be used within ToastProvider');
  return ctx;
}

function Toast({ toast, onRemove }) {
  const icons = {
    success: <CheckCircle size={15} color="var(--color-success)" />,
    error:   <XCircle    size={15} color="var(--color-danger)"  />,
    warning: <AlertTriangle size={15} color="var(--color-warning)" />,
    info:    <Info       size={15} color="var(--color-info)"    />,
  };

  return (
    <div className={`toast toast-${toast.type}`} role="alert">
      <span style={{ flexShrink: 0, marginTop: 1 }}>{icons[toast.type]}</span>
      <span style={{ flex: 1, fontSize: 'var(--text-sm)', color: 'var(--color-text-primary)', lineHeight: 'var(--leading-relaxed)' }}>
        {toast.message}
      </span>
      <button
        className="btn btn-ghost btn-icon btn-sm"
        style={{ flexShrink: 0 }}
        onClick={() => onRemove(toast.id)}
        aria-label="Dismiss"
      >
        <X size={13} />
      </button>
    </div>
  );
}
