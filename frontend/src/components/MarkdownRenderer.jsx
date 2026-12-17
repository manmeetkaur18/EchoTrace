import React from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';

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

      // Normalize \[ ... \] display math and \( ... \) inline math delimiters for remark-math
      normalized = normalized.replace(/\\\[([\s\S]*?)\\\]/g, (_, inner) => `\n\n$$\n${inner.trim()}\n$$\n\n`);
      normalized = normalized.replace(/\\\((.+?)\\\)/g, (_, inner) => `$${inner.trim()}$`);

      // Escape literal currency values like "$100" so they do not get parsed as inline math
      normalized = normalized.replace(/(^|[\s(])\$(\d[\d,]*(?:\.\d+)?)(?=[\s.,;!?)\]]|$)/g, '$1\\$$2');

      return normalized.replace(/\n{3,}/g, '\n\n');
    })
    .join('');
}

/**
 * MarkdownRenderer — Renders AI answers cleanly using ReactMarkdown with
 * GFM tables, KaTeX math notation, and safe element mapping (no raw HTML injection).
 */
export default function MarkdownRenderer({ content }) {
  if (!content) return null;
  const normalized = normalizeMarkdownNewlines(content);

  return (
    <div className="markdown-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[rehypeKatex]}
        components={{
          a: ({ node, ...props }) => (
            <a {...props} target="_blank" rel="noopener noreferrer" />
          ),
          table: ({ node, ...props }) => (
            <div className="markdown-table-wrap">
              <table {...props} />
            </div>
          ),
        }}
      >
        {normalized}
      </ReactMarkdown>
    </div>
  );
}
