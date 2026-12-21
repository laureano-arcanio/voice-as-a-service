// API publica del chat web (T4, docs/features/CHAT_WEB.md) y parser SSE. Sin la libreria de UI:
// este modulo solo usa fetch y ReadableStream. El EventSource no hace POST, por eso el stream se lee
// con read() y los eventos pueden venir partidos entre chunks.

export interface ChatMedia {
  type: 'image' | 'video';
  /** URL firmada del medio; null si no está disponible (venció o falta el archivo). */
  url: string | null;
  caption?: string | null;
  /** false si venció o no está disponible; las del evento `done` llegan disponibles. */
  available?: boolean;
}

export interface ChatMessage {
  role: 'user' | 'assistant';
  text: string;
  at?: string | null;
  media?: ChatMedia[];
}

export interface Transcript {
  messages: ChatMessage[];
  closed: boolean;
  busy: boolean;
}

export interface SessionCreated {
  session_token: string;
  expires_in: number;
  /** Apertura guardada de la conversacion; "" si el agente no tiene primer mensaje. */
  opening?: string;
}

export class ChatApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
    this.name = 'ChatApiError';
  }

  /** La sesion del visitante ya no sirve: se borra y se ofrece empezar otra conversacion. */
  get sessionLost(): boolean {
    return this.status === 401 || this.status === 410 || this.code === 'session_invalid' || this.code === 'chat_closed';
  }
}

export interface SseEvent {
  event: string;
  data: unknown;
}

/** Parser SSE incremental: `event:`/`data:` separados por linea en blanco, ignorando `: ping`. */
export class SseParser {
  private buffer = '';
  private event = '';
  private data: string[] = [];

  feed(chunk: string): SseEvent[] {
    this.buffer += chunk;
    const out: SseEvent[] = [];
    let index: number;
    while ((index = this.buffer.indexOf('\n')) !== -1) {
      const line = this.buffer.slice(0, index).replace(/\r$/, '');
      this.buffer = this.buffer.slice(index + 1);
      if (line === '') {
        const event = this.dispatch();
        if (event) out.push(event);
        continue;
      }
      if (line.startsWith(':')) continue;
      const colon = line.indexOf(':');
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? '' : line.slice(colon + 1);
      if (value.startsWith(' ')) value = value.slice(1);
      if (field === 'event') this.event = value;
      else if (field === 'data') this.data.push(value);
    }
    return out;
  }

  /** Cierra un evento que llego sin la linea en blanco final. */
  end(): SseEvent[] {
    const out = this.feed('\n\n');
    this.buffer = '';
    return out;
  }

  private dispatch(): SseEvent | null {
    if (!this.data.length) {
      this.event = '';
      return null;
    }
    const raw = this.data.join('\n');
    let data: unknown = raw;
    try {
      data = JSON.parse(raw);
    } catch {
      /* data que no es JSON queda como texto */
    }
    const event = this.event || 'message';
    this.event = '';
    this.data = [];
    return { event, data };
  }
}

function detailOf(body: unknown, status: number): string {
  if (body && typeof body === 'object') {
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === 'string' && detail) return detail;
  }
  return status ? `Error ${status}` : 'No se pudo conectar';
}

async function errorFrom(response: Response): Promise<ChatApiError> {
  let body: unknown = null;
  try {
    body = await response.json();
  } catch {
    /* sin cuerpo JSON */
  }
  const code = body && typeof body === 'object' && typeof (body as { code?: unknown }).code === 'string'
    ? (body as { code: string }).code
    : `http_${response.status}`;
  return new ChatApiError(response.status, code, detailOf(body, response.status));
}

export interface StreamHandlers {
  onDelta(text: string): void;
  onDone(text: string, ended: boolean, media: ChatMedia[]): void;
}

/** Normaliza los medios que llegan por SSE o la transcripción; ignora entradas con forma inválida. */
function parseMedia(raw: unknown): ChatMedia[] {
  if (!Array.isArray(raw)) return [];
  const out: ChatMedia[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== 'object') continue;
    const record = entry as Record<string, unknown>;
    if (record.type !== 'image' && record.type !== 'video') continue;
    const url = typeof record.url === 'string' && record.url ? record.url : null;
    const caption = typeof record.caption === 'string' ? record.caption : null;
    const available = typeof record.available === 'boolean' ? record.available : url !== null;
    out.push({ type: record.type, url, caption, available });
  }
  return out;
}

type FetchFn = (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>;

export class ChatApi {
  constructor(
    private readonly base: string,
    private readonly token: string,
    private readonly request: FetchFn = (input, init) => fetch(input, init),
  ) {}

  private url(path = ''): string {
    return `${this.base.replace(/\/+$/, '')}/${encodeURIComponent(this.token)}${path}`;
  }

  async createSession(turnstileToken: string, site: string, pageUrl: string): Promise<SessionCreated> {
    const response = await this.request(this.url('/sessions'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ turnstile_token: turnstileToken, site, page_url: pageUrl }),
    });
    if (!response.ok) throw await errorFrom(response);
    return (await response.json()) as SessionCreated;
  }

  async transcript(session: string): Promise<Transcript> {
    const response = await this.request(this.url('/messages'), {
      headers: { Authorization: `Bearer ${session}` },
    });
    if (!response.ok) throw await errorFrom(response);
    return (await response.json()) as Transcript;
  }

  async send(session: string, text: string, handlers: StreamHandlers, signal?: AbortSignal): Promise<void> {
    let response: Response;
    try {
      response = await this.request(this.url('/messages'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${session}` },
        body: JSON.stringify({ text }),
        signal,
      });
    } catch (error) {
      if (error instanceof ChatApiError) throw error;
      throw new ChatApiError(0, 'unavailable', 'No se pudo enviar el mensaje.');
    }
    if (!response.ok) throw await errorFrom(response);
    if (!response.body) throw new ChatApiError(0, 'unavailable', 'El servidor no devolvió la respuesta.');

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    const parser = new SseParser();
    let ended = false;
    let completed = false;

    const consume = (events: SseEvent[]) => {
      for (const { event, data } of events) {
        const payload = (data && typeof data === 'object' ? data : {}) as Record<string, unknown>;
        if (event === 'delta') {
          handlers.onDelta(typeof payload.text === 'string' ? payload.text : '');
        } else if (event === 'done') {
          completed = true;
          ended = payload.ended === true;
          handlers.onDone(
            typeof payload.message === 'string' ? payload.message : '',
            ended,
            parseMedia(payload.media),
          );
        } else if (event === 'error') {
          const code = typeof payload.code === 'string' ? payload.code : 'unavailable';
          throw new ChatApiError(503, code, typeof payload.detail === 'string' ? payload.detail : '');
        }
      }
    };

    try {
      for (;;) {
        const { done, value } = await reader.read();
        if (done) break;
        consume(parser.feed(decoder.decode(value, { stream: true })));
      }
      consume(parser.end());
    } finally {
      reader.releaseLock();
    }
    // Sin `done` el turno se cortó (reinicio de app, red): el mensaje no quedó guardado.
    if (!completed) throw new ChatApiError(0, 'unavailable', 'La respuesta se cortó.');
  }
}
