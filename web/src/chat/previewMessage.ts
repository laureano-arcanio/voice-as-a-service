// El `preview {draft}` que manda el panel (T7): solo se acepta de panel_origins.
import { CHAT_SOURCE, CHAT_VERSION, isPanelOrigin, type ChatData } from './protocol';

export interface PreviewEvent {
  origin: string;
  data: unknown;
}

/** El borrador de un `preview` valido (origen del panel); null para cualquier otro mensaje. */
export function previewDraft(event: PreviewEvent, panelOrigins: string[]): Partial<ChatData> | null {
  if (!isPanelOrigin(event.origin, panelOrigins)) return null;
  const message = event.data as { source?: string; v?: number; type?: string; draft?: unknown } | null;
  if (!message || message.source !== CHAT_SOURCE || message.v !== CHAT_VERSION || message.type !== 'preview') return null;
  if (!message.draft || typeof message.draft !== 'object') return null;
  return message.draft as Partial<ChatData>;
}

