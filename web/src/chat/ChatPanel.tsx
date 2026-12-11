// El panel del chat (encabezado, mensajes, composer y pie) sobre las primitivas de assistant-ui.
// Lo usan la app del iframe y la vista previa del panel; el runtime llega de afuera.
import type { CSSProperties } from 'react';
import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAuiState,
  type AssistantRuntime,
} from '@assistant-ui/react';
import { contrast, isHex, textOn } from '@/branding/color';
import { initials } from '@/lib/initials';
import type { ChatData } from './protocol';
import { ChatText } from './text';

const MAX_CHARS = 1000;

export interface ChatPanelProps {
  data: ChatData;
  runtime: AssistantRuntime;
  running?: boolean;
  disabled?: boolean;
  closed?: boolean;
  error?: string | null;
  preview?: boolean;
  onClose?: () => void;
  onRestart?: () => void;
}

function UserMessage() {
  return (
    <MessagePrimitive.Root className="chat-msg chat-msg-user">
      <MessagePrimitive.Parts />
    </MessagePrimitive.Root>
  );
}

function AssistantMessage() {
  return (
    <MessagePrimitive.Root className="chat-msg chat-msg-assistant">
      <MessagePrimitive.Parts components={{ Text: ChatText }} />
    </MessagePrimitive.Root>
  );
}

function Composer({ disabled }: { disabled?: boolean }) {
  const length = useAuiState((state) => state.composer.text.length);
  return (
    <>
      <ComposerPrimitive.Root className="chat-composer">
        <ComposerPrimitive.Input
          className="chat-input"
          placeholder="Escribí tu mensaje…"
          aria-label="Mensaje"
          name="message"
          maxLength={MAX_CHARS}
          rows={1}
          submitMode="enter"
          disabled={disabled}
        />
        <div className="chat-composer-foot">
          <span className="chat-counter">
            {length}/{MAX_CHARS}
          </span>
          <ComposerPrimitive.Send type="button" className="chat-send" disabled={disabled}>
            Enviar
          </ComposerPrimitive.Send>
        </div>
      </ComposerPrimitive.Root>
      {/* Turnstile interaction-only: vacio no ocupa lugar; si Cloudflare pide un desafio, se ve aca. */}
      <div id="chat-turnstile" className="chat-turnstile" />
    </>
  );
}

function safeHttp(value?: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

export function ChatPanel({
  data,
  runtime,
  running = false,
  disabled = false,
  closed = false,
  error = null,
  preview = false,
  onClose,
  onRestart,
}: ChatPanelProps) {
  const accent = isHex(data.color ?? '') ? (data.color as string) : '#2456e6';
  const ink = textOn(accent);
  const title = data.title || 'Chat';
  const privacy = safeHttp(data.privacy_url);
  const home = safeHttp(data.home_url);
  const style = {
    '--chat-accent': accent,
    '--chat-accent-ink': ink,
    '--chat-focus': contrast(accent, '#ffffff') >= 3 ? accent : ink,
  } as CSSProperties;

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <div className={`chat-shell${preview ? ' chat-shell-preview' : ''}`} style={style}>
        <header className="chat-header">
          <div className="chat-avatar" aria-hidden="true">
            {data.image_url ? <img src={data.image_url} alt="" /> : initials(title)}
          </div>
          <div className="chat-id">
            <p className="chat-title">{title}</p>
            {data.subtitle ? <p className="chat-subtitle">{data.subtitle}</p> : null}
          </div>
          {onClose ? (
            <button type="button" className="chat-close" aria-label="Cerrar chat" onClick={onClose}>
              <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
                <path
                  d="M6 6l12 12M18 6L6 18"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            </button>
          ) : null}
        </header>

        <div className="chat-banners">
          {!data.found ? (
            <p className="chat-banner" role="status">
              Este chat no está disponible.
            </p>
          ) : !data.available ? (
            <p className="chat-banner" role="status">
              El chat no está disponible en este momento.
            </p>
          ) : null}
          {error ? (
            <p className="chat-banner chat-banner-error" role="alert">
              {error}
            </p>
          ) : null}
          {closed ? (
            <div className="chat-banner" role="status">
              <span>La conversación terminó.</span>{' '}
              {onRestart ? (
                <button type="button" className="chat-link-button" onClick={onRestart}>
                  Empezar otra conversación
                </button>
              ) : null}
            </div>
          ) : null}
        </div>

        <ThreadPrimitive.Root className="chat-thread">
          <ThreadPrimitive.Viewport className="chat-viewport" autoScroll>
            <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
          </ThreadPrimitive.Viewport>
        </ThreadPrimitive.Root>
        {running ? (
          <p className="chat-typing" role="status">
            <span className="chat-dot" />
            <span className="chat-dot" />
            <span className="chat-dot" />
            <span className="chat-sr">Escribiendo…</span>
          </p>
        ) : null}

        <div className="chat-compose-area">
          <Composer disabled={disabled} />
        </div>

        {(privacy || !data.hide_branding) && (
          <footer className="chat-foot">
            {privacy ? (
              <a href={privacy} target="_blank" rel="noopener noreferrer">
                Privacidad
              </a>
            ) : (
              <span />
            )}
            {!data.hide_branding ? (
              <span>
                con{' '}
                {home ? (
                  <a href={home} target="_blank" rel="noopener noreferrer">
                    Atentina
                  </a>
                ) : (
                  'Atentina'
                )}
              </span>
            ) : null}
          </footer>
        )}
      </div>
    </AssistantRuntimeProvider>
  );
}
