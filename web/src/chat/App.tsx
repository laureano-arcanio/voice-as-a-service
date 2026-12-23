// UI del iframe del chat web (docs/features/CHAT_WEB.md): React + primitivas de assistant-ui.
// El bootstrap (main.ts) importa `mount` la primera vez que el visitante abre la burbuja.
import '@fontsource-variable/figtree';
import '@fontsource-variable/bricolage-grotesque';
import './chat.css';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import {
  useExternalStoreRuntime,
  type AppendMessage,
  type AssistantRuntime,
  type ThreadMessageLike,
} from '@assistant-ui/react';
import { ChatApi, ChatApiError, type ChatMedia, type ChatMessage } from './api';
import { ChatPanel } from './ChatPanel';
import { Preview } from './Preview';
import { CHAT_SOURCE, CHAT_VERSION, type ChatData } from './protocol';
import { clearSession, readSession, saveSession } from './session';
import { replaceOpening, welcomeMessages } from './welcome';
import { CaptchaError, turnstileToken } from './turnstile';

export interface MountOptions {
  page?: string;
}

let sequence = 0;

function nextId(prefix: string): string {
  sequence += 1;
  return `${prefix}-${Date.now().toString(36)}-${sequence}`;
}

function textOf(message: AppendMessage): string {
  return message.content.map((part) => (part.type === 'text' ? part.text : '')).join('');
}

function complete(
  id: string,
  role: 'user' | 'assistant',
  text: string,
  media?: ChatMedia[],
): ThreadMessageLike {
  // Respuesta solo con medios: sin texto vacio, solo las imagenes o videos.
  const content: ThreadMessageLike['content'] =
    role === 'assistant' && media && media.length
      ? [
          ...(text ? [{ type: 'text' as const, text }] : []),
          { type: 'data-media' as const, data: media },
        ]
      : [{ type: 'text', text }];
  const message: ThreadMessageLike = { id, role, content };
  // El estado del turno es solo de los mensajes del asistente.
  return role === 'assistant' ? { ...message, status: { type: 'complete', reason: 'stop' } } : message;
}

function runningMessage(id: string, text: string): ThreadMessageLike {
  return { id, role: 'assistant', content: [{ type: 'text', text }], status: { type: 'running' } };
}

function toThread(message: ChatMessage, index: number): ThreadMessageLike {
  return complete(
    `restored-${index}`,
    message.role === 'user' ? 'user' : 'assistant',
    message.text,
    message.media,
  );
}

/** Origen del sitio del cliente (o del panel): el `site` de la sesion y el destino de `close`. */
function parentOrigin(): string {
  try {
    const ancestor = (window.location as Location & { ancestorOrigins?: DOMStringList }).ancestorOrigins?.[0];
    if (ancestor && ancestor !== 'null') return ancestor;
  } catch {
    /* Safari y Firefox no tienen ancestorOrigins */
  }
  try {
    return document.referrer ? new URL(document.referrer).origin : '';
  } catch {
    return '';
  }
}

interface ChatProps {
  data: ChatData;
  page: string;
}

function Chat({ data, page }: ChatProps) {
  const token = data.token ?? '';
  const api = useMemo(
    () => new ChatApi(data.api_base || '/api/v1/public/web-widgets', token),
    [data.api_base, token],
  );
  const [messages, setMessages] = useState<ThreadMessageLike[]>(() => welcomeMessages(data.opening));
  const [running, setRunning] = useState(false);
  const [closed, setClosed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Con una sesion guardada el composer espera la transcripcion (no se pisan los mensajes).
  const [resume] = useState(() => (data.found && data.available && token ? readSession(token) : null));
  const [restoring, setRestoring] = useState(Boolean(resume));
  const sessionRef = useRef<string | null>(null);
  const runtimeRef = useRef<AssistantRuntime | null>(null);
  const restored = useRef(false);
  const unavailable = !data.found || !data.available;

  // Retomar al recargar: si hay sesion guardada, GET messages. 401: se borra y queda la bienvenida.
  useEffect(() => {
    if (restored.current || unavailable || !token) return;
    restored.current = true;
    if (!resume) return;
    sessionRef.current = resume;
    let cancelled = false;
    api
      .transcript(resume)
      .then((transcript) => {
        if (cancelled) return;
        setMessages(transcript.messages.map(toThread));
        setClosed(transcript.closed);
      })
      .catch((failure) => {
        if (cancelled) return;
        if (failure instanceof ChatApiError && failure.sessionLost) {
          clearSession(token);
          sessionRef.current = null;
        }
      })
      .finally(() => {
        if (!cancelled) setRestoring(false);
      });
    return () => {
      cancelled = true;
    };
  }, [api, resume, token, unavailable]);

  const onNew = useCallback(
    async (message: AppendMessage) => {
      const text = textOf(message).trim();
      if (!text || unavailable) return;
      setError(null);
      const userId = nextId('user');
      setMessages((previous) => [...previous, complete(userId, 'user', text)]);
      setRunning(true);
      let assistantId: string | null = null;
      let accumulated = '';

      const fail = (failure: unknown) => {
        const lost = failure instanceof ChatApiError && failure.sessionLost;
        const captcha = failure instanceof CaptchaError || failure === 'captcha_unavailable';
        const code = failure instanceof ChatApiError ? failure.code : '';
        setMessages((previous) => previous.filter((item) => item.id !== userId && item.id !== assistantId));
        if (lost) {
          clearSession(token);
          sessionRef.current = null;
          setClosed(true);
          setError(null);
        } else {
          setError(
            code === 'unavailable'
              ? 'El chat no está disponible en este momento.'
              : captcha
                ? 'No pudimos verificar que seas una persona. Probá de nuevo.'
                : code === 'rate_limited' || code === 'turn_in_progress' || code === 'busy'
                  ? 'Esperá un momento antes de volver a escribir.'
                  : 'No pudimos enviar tu mensaje. Probá de nuevo.',
          );
        }
        // El mensaje vuelve al composer (el de la sesion perdida tambien, para reenviarlo en otra).
        runtimeRef.current?.thread.composer.setText(text);
      };

      try {
        let session = sessionRef.current;
        if (!session) {
          const container = document.getElementById('chat-turnstile');
          if (!data.turnstile_site_key || !container) throw 'captcha_unavailable';
          const captcha = await turnstileToken(data.turnstile_site_key, container);
          const created = await api.createSession(captcha, parentOrigin(), page);
          setMessages((previous) => replaceOpening(previous, created.opening));
          session = created.session_token;
          saveSession(token, session);
          sessionRef.current = session;
        }
        await api.send(session, text, {
          onDelta: (delta) => {
            if (!delta) return;
            accumulated += delta;
            const id = (assistantId ??= nextId('assistant'));
            setMessages((previous) => {
              if (!previous.some((item) => item.id === id)) {
                return [...previous, runningMessage(id, accumulated)];
              }
              return previous.map((item) =>
                item.id === id ? { ...item, content: [{ type: 'text', text: accumulated }] } : item,
              );
            });
          },
          onDone: (final, ended, media) => {
            if (ended) setClosed(true);
            const id = (assistantId ??= nextId('assistant'));
            const finalText = final || accumulated;
            setMessages((previous) => {
              if (!previous.some((item) => item.id === id)) {
                return [...previous, complete(id, 'assistant', finalText, media)];
              }
              return previous.map((item) =>
                item.id === id ? complete(id, 'assistant', finalText, media) : item,
              );
            });
          },
        });
      } catch (failure) {
        fail(failure);
      } finally {
        setRunning(false);
      }
    },
    [api, data.turnstile_site_key, page, token, unavailable],
  );

  const restart = useCallback(() => {
    clearSession(token);
    sessionRef.current = null;
    setMessages(welcomeMessages(data.opening));
    setClosed(false);
    setError(null);
  }, [data, token]);

  const close = useCallback(() => {
    const target = parentOrigin();
    if (!target) return;
    window.parent.postMessage({ source: CHAT_SOURCE, v: CHAT_VERSION, type: 'close' }, target);
  }, []);

  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages,
    isRunning: running,
    isDisabled: unavailable || closed || restoring,
    isSendDisabled: running,
    onNew,
    convertMessage: (message) => message,
  });

  useEffect(() => {
    runtimeRef.current = runtime;
  }, [runtime]);

  return (
    <ChatPanel
      data={data}
      runtime={runtime}
      running={running}
      disabled={unavailable || closed || restoring}
      closed={closed}
      error={unavailable ? null : error}
      loading={restoring}
      onClose={close}
      onRestart={restart}
    />
  );
}

let mounted: Root | null = null;

export function mount(root: HTMLElement, data: ChatData, options: MountOptions = {}): void {
  mounted ??= createRoot(root);
  const preview = new URLSearchParams(window.location.search).get('preview') === '1';
  mounted.render(preview ? <Preview data={data} page={options.page ?? ''} /> : <Chat data={data} page={options.page ?? ''} />);
}
