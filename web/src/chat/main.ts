// Bootstrap del iframe del chat web (docs/features/CHAT_WEB.md). Solo protocolo y datos: el chat
// (React + assistant-ui) se carga con import() la primera vez que el visitante abre la burbuja.
import { CHAT_SOURCE, CHAT_VERSION, isAllowedParent, isPanelOrigin, type ChatData } from './protocol';

const data: ChatData = JSON.parse(document.getElementById('chat-data')?.textContent || '{"found":false}');
const root = document.getElementById('chat-root');
const panelOrigins = data.panel_origins ?? [];
const allowedHosts = data.allowed_hosts ?? [];

let page = '';
let mounted = false;

function hostAllowed(origin: string): boolean {
  return origin === location.origin || isAllowedParent(origin, allowedHosts, panelOrigins);
}

function replyReady(target: WindowProxy, targetOrigin: string): void {
  target.postMessage(
    {
      source: CHAT_SOURCE,
      v: CHAT_VERSION,
      type: 'ready',
      available: Boolean(data.found && data.available),
      color: data.color ?? '',
      position: data.position === 'left' ? 'left' : 'right',
      title: data.title ?? '',
    },
    targetOrigin,
  );
}

async function open(): Promise<void> {
  if (!root || mounted) return;
  mounted = true;
  const { mount } = await import('./App');
  mount(root, data, { page });
}

window.addEventListener('message', (event) => {
  const message = event.data as { source?: string; v?: number; type?: string; page?: string; draft?: Partial<ChatData> };
  if (!message || message.source !== CHAT_SOURCE || message.v !== CHAT_VERSION) return;
  // Solo el padre de verdad; el origen, despues de validarlo. Nunca se responde a '*'.
  if (event.source !== window.parent) return;

  if (message.type === 'init') {
    if (!hostAllowed(event.origin)) return;
    page = typeof message.page === 'string' ? message.page : '';
    replyReady(event.source as WindowProxy, event.origin);
  } else if (message.type === 'open') {
    void open();
  } else if (message.type === 'preview') {
    // Vista previa del panel: nunca llama a la API, solo muestra el borrador.
    if (!isPanelOrigin(event.origin, panelOrigins)) return;
    replyReady(event.source as WindowProxy, event.origin);
    Object.assign(data, message.draft ?? {});
    void open();
  }
});
