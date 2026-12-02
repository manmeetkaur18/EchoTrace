import React from 'react';
import ReactMarkdown from 'react-markdown';

/**
 * Safely normalizes literal escaped newline sequences (e.g. "\\n\\n") in prose
 * into real Markdown newline breaks without touching fenced code blocks, inline
 * code spans, or non-newline backslash paths (e.g. C:\new_folder).
 */
export function normalizeMarkdownNewlines(text) {
  if (typeof text !== 'string' || !text) return '';

  // Split by fenced code blocks (```...```) and inline code (`...`)
  const parts = text.split(/(```[\s\S]*?```|`[^`\n]+`)/g);

  return parts
    .map((part) => {
      if (!part || part.startsWith('`')) {
        return part;
      }

      let normalized = part.replace(/\r\n/g, '\n');
      normalized = normalized.replace(/\\r\\n/g, '\\n');
      normalized = normalized.replace(/(?:\\n){2,}/g, '\n\n');
      normalized = normalized.replace(/(?<![A-Za-z]:)([:!?.;,)\]*'"])\s*\\n(?![a-z_])/g, '$1\n');
      normalized = normalized.replace(
        /\\n(?=\s*(?:\d{1,2}\.\s|[-*+]\s|#{1,6}\s|>|\*\*|[A-Z]))/g,
        '\n'
      );
      return normalized.replace(/\n{3,}/g, '\n\n');
    })
    .join('');
}

/**
 * MarkdownRenderer — Renders AI answers cleanly using ReactMarkdown with
 * safe element mapping (no raw HTML injection) and cohesive typography.
 */
export default function MarkdownRenderer({ content }) {
  if (!content) return null;
  const normalized = normalizeMarkdownNewlines(content);

  return (
    <div className="markdown-body">
      <ReactMarkdown
        components={{
          a: ({ node, ...props }) => (
            <a {...props} target="_blank" rel="noopener noreferrer" />
          ),
        }}
      >
        {normalized}
      </ReactMarkdown>
    </div>
  );
}
