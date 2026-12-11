// Vista previa del panel del agente (T7): pagina de fondo, burbuja y panel abierto con el borrador
// que manda el panel por `preview`. Solo acepta mensajes de panel_origins y nunca llama a la API.
import { useEffect, useMemo, useState } from 'react';
import { useExternalStoreRuntime, type ThreadMessageLike } from '@assistant-ui/react';
import { isHex, textOn } from '@/branding/color';
import { ChatPanel } from './ChatPanel';
import type { ChatData } from './protocol';
import { previewDraft } from './previewMessage';

function welcome(text?: string): ThreadMessageLike[] {
  const clean = (text ?? '').trim();
  return clean
    ? [{ id: 'preview-welcome', role: 'assistant', content: [{ type: 'text', text: clean }], status: { type: 'complete', reason: 'stop' } }]
    : [];
}

export function Preview({ data: initial, page: _page }: { data: ChatData; page?: string }) {
  const origins = useMemo(() => initial.panel_origins ?? [], [initial.panel_origins]);
  const [data, setData] = useState<ChatData>(initial);
  const [open, setOpen] = useState(true);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      // Solo el padre de verdad y solo un panel: el borrador no viene del sitio del cliente.
      if (event.source !== window.parent) return;
      const draft = previewDraft(event, origins);
      if (draft) setData((previous) => ({ ...previous, ...draft }));
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [origins]);

  const messages = useMemo(() => welcome(data.welcome_text), [data.welcome_text]);
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages,
    isDisabled: true,
    isRunning: false,
    onNew: async () => {},
    convertMessage: (message) => message,
  });
  const accent = isHex(data.color ?? '') ? (data.color as string) : '#2456e6';

  return (
    <div className="preview">
      <div className="preview-site" aria-hidden="true">
        <div className="preview-bar">
          <span className="preview-logo" />
          <span className="preview-nav" />
          <span className="preview-nav" />
          <span className="preview-nav short" />
        </div>
        <div className="preview-body">
          <p className="preview-eyebrow">Sitio del cliente</p>
          <h1>Tu sitio web</h1>
          <p>Así se ve el chat en una página cualquiera.</p>
          <div className="preview-card">
            <span />
            <span />
            <span className="short" />
          </div>
        </div>
      </div>

      {open ? (
        <div className="preview-panel">
          <ChatPanel data={data} runtime={runtime} disabled preview onClose={() => setOpen(false)} />
        </div>
      ) : (
        <button
          type="button"
          className="preview-bubble"
          style={{ background: accent, color: textOn(accent) }}
          aria-label="Abrir el chat"
          onClick={() => setOpen(true)}
        >
          <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
            <path
              d="M4 4h16a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H9l-5 4v-4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z"
              fill="currentColor"
            />
          </svg>
        </button>
      )}
    </div>
  );
}
