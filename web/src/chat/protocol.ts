// Protocolo del chat web entre el loader (web/public/widget.js) y el iframe (esta entrada de Vite).
// Todos los mensajes: { source: 'atentina-chat', v: 1, type, ... }. Los datos de la pagina los completa
// el server en #chat-data (app/api/web_chat_host.py).

export const CHAT_SOURCE = 'atentina-chat';
export const CHAT_VERSION = 1;

export interface ChatData {
  found: boolean;
  token?: string;
  available?: boolean;
  title?: string;
  subtitle?: string;
  image_url?: string | null;
  color?: string;
  position?: 'left' | 'right';
  welcome_text?: string;
  privacy_url?: string;
  hide_branding?: boolean;
  turnstile_site_key?: string;
  /** Dominios permitidos del widget (host, o `*.x`), sin esquema. */
  allowed_hosts?: string[];
  /** Origenes del panel (APP_ORIGINS), para la vista previa. */
  panel_origins?: string[];
  api_base?: string;
  home_url?: string;
}

export interface InitMessage {
  source: typeof CHAT_SOURCE;
  v: typeof CHAT_VERSION;
  type: 'init';
  page?: string;
}

export interface OpenMessage {
  source: typeof CHAT_SOURCE;
  v: typeof CHAT_VERSION;
  type: 'open';
}

export interface PreviewMessage {
  source: typeof CHAT_SOURCE;
  v: typeof CHAT_VERSION;
  type: 'preview';
  draft?: Partial<ChatData>;
}

export interface ReadyMessage {
  source: typeof CHAT_SOURCE;
  v: typeof CHAT_VERSION;
  type: 'ready';
  available: boolean;
  color: string;
  position: 'left' | 'right';
  title: string;
}

export interface CloseMessage {
  source: typeof CHAT_SOURCE;
  v: typeof CHAT_VERSION;
  type: 'close';
}

export type LoaderMessage = InitMessage | OpenMessage;
export type IframeMessage = ReadyMessage | CloseMessage;

/** Misma regla que `web_widgets.host_matches`: exacto, o subdominio de `*.x` (no `x`). */
export function hostMatches(host: string, patterns: string[]): boolean {
  const target = (host || '').trim().toLowerCase().replace(/\.$/, '');
  return (patterns || []).some((raw) => {
    const pattern = raw.trim().toLowerCase();
    if (pattern.startsWith('*.')) {
      const base = pattern.slice(2);
      return target !== base && target.endsWith(`.${base}`);
    }
    return target === pattern;
  });
}

function hostOf(origin: string): string {
  try {
    return new URL(origin).host.toLowerCase();
  } catch {
    return '';
  }
}

/** El padre puede mandar `init`: es uno de los dominios del widget, o uno del panel. */
export function isAllowedParent(origin: string, allowedHosts: string[], panelOrigins: string[]): boolean {
  if (!origin || origin === 'null') return false;
  const clean = origin.replace(/\/$/, '').toLowerCase();
  if ((panelOrigins || []).some((panel) => panel.replace(/\/$/, '').toLowerCase() === clean)) return true;
  return hostMatches(hostOf(origin), allowedHosts || []);
}

export function isPanelOrigin(origin: string, panelOrigins: string[]): boolean {
  const clean = origin.replace(/\/$/, '').toLowerCase();
  return (panelOrigins || []).some((panel) => panel.replace(/\/$/, '').toLowerCase() === clean);
}
