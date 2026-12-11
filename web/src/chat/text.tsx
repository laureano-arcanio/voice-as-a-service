// Texto del modelo como texto plano (sin dangerouslySetInnerHTML): saltos de linea por CSS y solo
// URLs http(s) como <a> de React, en pestana nueva y sin acceso al opener.
import type { ReactNode } from 'react';
import { segments } from './links';

export function ChatText({ text }: { text: string }): ReactNode {
  return segments(text).map((segment, index) =>
    segment.href ? (
      <a key={index} href={segment.href} target="_blank" rel="noopener noreferrer">
        {segment.text}
      </a>
    ) : (
      <span key={index}>{segment.text}</span>
    ),
  );
}
