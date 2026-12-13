// Texto del modelo en el chat: Markdown seguro (ver markdown.tsx).
import type { ReactNode } from 'react';
import { Markdown } from './markdown';

export function ChatText({ text }: { text: string }): ReactNode {
  return <Markdown text={text} />;
}
