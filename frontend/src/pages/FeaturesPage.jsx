import React from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Sparkles,
  FileAudio,
  Search,
  Columns2,
  Shield,
  Upload,
  ArrowRight,
  Clock,
  CheckCircle2,
} from 'lucide-react';

const ICON_MAP = {
  transcription: FileAudio,
  'sequential-rag': Search,
  workspace: Columns2,
  isolation: Shield,
};

export default function FeaturesPage({ publicOverview, user, onRequestUpload }) {
  const navigate = useNavigate();
  const features = publicOverview?.features || [];
  const capabilities = publicOverview?.public_capabilities || {};
  const demo = publicOverview?.demo_recording;

  return (
    <div className="page-content" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-6)' }}>
      {/* Hero */}
      <div
        className="hero-card"
        style={{
          display: 'flex',
          flexDirection: 'column',
          gap: 'var(--space-3)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <span className="badge badge-ready" style={{ fontSize: '11px' }}>
            <Sparkles size={11} /> How EchoTrace Helps You
          </span>
        </div>
        <h2 style={{ fontSize: 'var(--text-2xl)', fontWeight: 'var(--weight-bold)' }}>
          Find What Was Said, Check the Exact Moment, Move Faster
        </h2>
        <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', maxWidth: 680, lineHeight: 'var(--leading-relaxed)' }}>
          {publicOverview?.tagline ||
            'Upload audio or video or paste a supported link to turn hours of recordings into searchable transcripts and timestamped answers.'}
        </p>
        <div style={{ display: 'flex', gap: 'var(--space-2)', flexWrap: 'wrap', marginTop: 'var(--space-1)' }}>
          <button className="btn btn-primary" onClick={() => onRequestUpload?.('file')}>
            <Upload size={14} /> {user ? 'Add Recording' : 'Sign In to Get Started'}
          </button>
          <button className="btn btn-secondary" onClick={() => navigate('/')}>
            Back to Dashboard <ArrowRight size={13} />
          </button>
        </div>
      </div>

      {/* Feature Grid */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))',
          gap: 'var(--space-4)',
        }}
      >
        {features.map((feat) => {
          const Icon = ICON_MAP[feat.id] || CheckCircle2;
          return (
            <div key={feat.id} className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
              <div
                style={{
                  width: 36,
                  height: 36,
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--color-accent-subtle)',
                  border: '1px solid var(--color-accent-border)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  color: 'var(--color-accent-fg)',
                }}
              >
                <Icon size={18} />
              </div>
              <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)' }}>
                {feat.title}
              </h3>
              <p style={{ fontSize: 'var(--text-sm)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                {feat.description}
              </p>
            </div>
          );
        })}
      </div>

      {/* What you can upload & import */}
      <div className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)' }}>
          What You Can Add
        </h3>
        <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
          Upload common audio and video files directly or paste a supported public link.
        </p>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
          {(capabilities.supported_formats || ['MP4', 'WebM', 'MP3', 'WAV', 'M4A']).map((fmt) => (
            <span key={fmt} className="badge" style={{ fontFamily: 'var(--font-mono)', fontSize: '11px' }}>
              {fmt}
            </span>
          ))}
        </div>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
          {(capabilities.supported_sources || []).map((src) => (
            <span key={src} className="badge badge-ready" style={{ fontSize: '11px' }}>
              {src}
            </span>
          ))}
        </div>
      </div>

      {/* Clearly Marked Sample Demo Output */}
      {demo && (
        <div className="card" style={{ padding: 'var(--space-5)', display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
            <div>
              <span className="badge badge-processing" style={{ fontSize: '10px', textTransform: 'uppercase', marginBottom: 6 }}>
                Demo Data — Sample Output
              </span>
              <h3 style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--weight-semibold)' }}>
                {demo.title}
              </h3>
            </div>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 'var(--text-xs)', color: 'var(--color-text-muted)' }}>
              <Clock size={12} /> {demo.duration_label}
            </span>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 'var(--space-4)' }}>
            <div style={{ background: 'var(--color-bg-elevated)', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-lg)', padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase' }}>
                Sample Timestamped Transcript
              </p>
              {(demo.sample_transcript || []).map((seg, i) => (
                <div key={i} style={{ display: 'flex', gap: 'var(--space-2)', fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)' }}>
                  <span style={{ fontFamily: 'var(--font-mono)', color: 'var(--color-accent-fg)', flexShrink: 0 }}>{seg.timestamp}</span>
                  <span>{seg.text}</span>
                </div>
              ))}
            </div>

            {demo.sample_qa && (
              <div style={{ background: 'var(--color-bg-elevated)', border: '1px solid var(--color-border-subtle)', borderRadius: 'var(--radius-lg)', padding: 'var(--space-4)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-muted)', textTransform: 'uppercase' }}>
                  Sample Grounded Q&amp;A
                </p>
                <p style={{ fontSize: 'var(--text-xs)', fontWeight: 'var(--weight-semibold)', color: 'var(--color-text-primary)' }}>
                  Q: {demo.sample_qa.question}
                </p>
                <p style={{ fontSize: 'var(--text-xs)', color: 'var(--color-text-secondary)', lineHeight: 'var(--leading-relaxed)' }}>
                  {demo.sample_qa.answer}
                </p>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  {(demo.sample_qa.cited_timestamps || []).map((ts) => (
                    <span key={ts} className="ts-pill" style={{ cursor: 'default' }}>
                      {ts}
                    </span>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
