import { useCallback, useEffect, useMemo, useRef } from 'react';
import { CHAT_SOURCE, CHAT_VERSION, type ChatData } from '@/chat/protocol';

export type WebChatDraft = Partial<
  Pick<
    ChatData,
    | 'title'
    | 'subtitle'
    | 'image_url'
    | 'color'
    | 'position'
    | 'privacy_url'
  >
>;

/**
 * La página `?preview=1` del iframe, con el borrador de la apariencia. Manda `preview {draft}`
 * con `targetOrigin` = origen de `page_url` al cargar, en cada cambio y al `ready` (sin repetir
 * el mismo borrador, para no entrar en un ida y vuelta con el iframe).
 */
export function WebChatPreview({
  pageUrl,
  version,
  draft,
}: {
  pageUrl: string;
  version: number;
  draft: WebChatDraft;
}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const sent = useRef('');
  const target = useMemo(() => {
    try {
      const url = new URL(pageUrl, window.location.origin);
      url.searchParams.set('preview', '1');
      url.searchParams.set('v', String(version));
      return { src: url.toString(), origin: url.origin };
    } catch {
      return null;
    }
  }, [pageUrl, version]);

  const send = useCallback(() => {
    const win = frame.current?.contentWindow;
    if (!win || !target) return;
    const clean = JSON.stringify(draft);
    if (clean === sent.current) return;
    sent.current = clean;
    win.postMessage({ source: CHAT_SOURCE, v: CHAT_VERSION, type: 'preview', draft }, target.origin);
  }, [draft, target]);

  useEffect(() => send(), [send]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (!target || event.source !== frame.current?.contentWindow || event.origin !== target.origin)
        return;
      const message = event.data as { source?: string; v?: number; type?: string } | null;
      if (message?.source !== CHAT_SOURCE || message.v !== CHAT_VERSION || message.type !== 'ready')
        return;
      send();
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [send, target]);

  if (!target) return null;
  return (
    <iframe
      ref={frame}
      src={target.src}
      title="Vista previa del chat web"
      onLoad={() => {
        sent.current = '';
        send();
      }}
      style={{ width: '100%', height: 480, border: 0, borderRadius: 12, background: '#f4f5f9' }}
    />
  );
}
