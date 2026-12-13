// Markdown (GFM) del texto del modelo, sin HTML crudo: react-markdown no interpreta HTML sin rehype-raw.
// Enlaces solo http(s) en pestana nueva; las imagenes no se cargan (enlace o texto alternativo).
import type { ComponentProps, ReactNode } from 'react';
import ReactMarkdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { safeHttp } from './links';
import './markdown.css';

const REMARK = [remarkGfm];

function Link({ href, children }: ComponentProps<'a'>): ReactNode {
  const safe = href ? safeHttp(href) : null;
  if (!safe) return <>{children}</>;
  return (
    <a href={safe} target="_blank" rel="noopener noreferrer">
      {children}
    </a>
  );
}

function Image({ src, alt }: ComponentProps<'img'>): ReactNode {
  const safe = typeof src === 'string' ? safeHttp(src) : null;
  const label = alt || safe || '';
  if (!safe) return <>{alt}</>;
  return (
    <a href={safe} target="_blank" rel="noopener noreferrer">
      {label}
    </a>
  );
}

const COMPONENTS: Components = {
  a: Link,
  img: Image,
  table: ({ children }) => (
    <div className="chat-md-table">
      <table>{children}</table>
    </div>
  ),
};

export function Markdown({ text }: { text: string }): ReactNode {
  return (
    <div className="chat-md">
      <ReactMarkdown remarkPlugins={REMARK} components={COMPONENTS} urlTransform={(url) => url}>
        {text}
      </ReactMarkdown>
    </div>
  );
}
