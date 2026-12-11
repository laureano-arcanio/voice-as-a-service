// Bootstrap del iframe del chat web (docs/features/CHAT_WEB.md). Solo protocolo, datos y el
// cargador: React + assistant-ui se baja con import() al abrir la burbuja (y se precarga en un
// rato libre despues del init, si el chat esta disponible).
import './loading.css';
import { renderLoadError, renderLoading } from './loading';
import { CHAT_SOURCE, CHAT_VERSION, isAllowedParent, isPanelOrigin, type ChatData } from './protocol';

const data: ChatData = JSON.parse(document.getElementById('chat-data')?.textContent || '{"found":false}');
const root = document.getElementById('chat-root');
const panelOrigins = data.panel_origins ?? [];
const allowedHosts = data.allowed_hosts ?? [];

let page = '';
let mounted = false;
let preloaded = false;
let loadFailed = false;
let parentOrigin: string | null = null;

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

/** Cierra el panel desde el cargador, solo al origen del `init` ya validado. Nunca a '*'. */
function closeChat(): void {
  if (!parentOrigin) return;
  window.parent.postMessage({ source: CHAT_SOURCE, v: CHAT_VERSION, type: 'close' }, parentOrigin);
}

/** Deja el chunk de App en cache sin montar: el import() de open() resuelve al instante. */
function preload(): void {
  if (preloaded || !data.found || !data.available) return;
  preloaded = true;
  const run = () => {
    void import('./App').catch(() => {});
  };
  const win = window as Window & { requestIdleCallback?: (cb: () => void, opts?: { timeout: number }) => void };
  if (win.requestIdleCallback) win.requestIdleCallback(run, { timeout: 2500 });
  else window.setTimeout(run, 2000);
}

async function open(): Promise<void> {
  if (!root || mounted) return;
  mounted = true;
  renderLoading(root, { color: data.color, onClose: parentOrigin ? closeChat : undefined });
  try {
    const { mount } = await import('./App');
    mount(root, data, { page });
    loadFailed = false;
  } catch (error) {
    mounted = false;
    console.error('[chat web] no se pudo cargar la app', error);
    const retryFailed = loadFailed;
    loadFailed = true;
    renderLoadError(root, {
      onRetry: () => void open(),
      onClose: parentOrigin ? closeChat : undefined,
      retryFailed,
    });
  }
}

window.addEventListener('message', (event) => {
  const message = event.data as { source?: string; v?: number; type?: string; page?: string; draft?: Partial<ChatData> };
  if (!message || message.source !== CHAT_SOURCE || message.v !== CHAT_VERSION) return;
  // Solo el padre de verdad; el origen, despues de validarlo. Nunca se responde a '*'.
  if (event.source !== window.parent) return;

  if (message.type === 'init') {
    if (!hostAllowed(event.origin)) return;
    parentOrigin = event.origin;
    page = typeof message.page === 'string' ? message.page : '';
    replyReady(event.source as WindowProxy, event.origin);
    preload();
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
