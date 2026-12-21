// El panel del chat (encabezado, mensajes, composer y pie) sobre las primitivas de assistant-ui.
// Lo usan la app del iframe y la vista previa del panel; el runtime llega de afuera.
import type { CSSProperties } from 'react';
import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  type AssistantRuntime,
} from '@assistant-ui/react';
import { contrast, isHex, textOn } from '@/branding/color';
import { initials } from '@/lib/initials';
import type { ChatMedia } from './api';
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
  loading?: boolean;
  onClose?: () => void;
  onRestart?: () => void;
}

function safeMediaUrl(value?: string | null): string | null {
  if (!value) return null;
  if (value.startsWith('/') && !value.startsWith('//')) return value;
  try {
    const url = new URL(value);
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

function ChatMediaList({ items }: { items: ChatMedia[] }) {
  if (!items.length) return null;
  return (
    <div className="chat-media">
      {items.map((item, index) => {
        const url = item.available === false ? null : safeMediaUrl(item.url);
        const label = item.type === 'video' ? 'Video' : 'Imagen';
        const caption = item.caption?.trim() ? (
          <figcaption className="chat-media-caption">{item.caption}</figcaption>
        ) : null;
        if (!url) {
          return (
            <p key={index} className="chat-media-unavailable" role="status">
              {label} no disponible
            </p>
          );
        }
        return (
          <figure key={index} className="chat-media-item">
            {item.type === 'video' ? (
              <video controls preload="metadata" src={url} />
            ) : (
              <img src={url} alt={item.caption?.trim() || 'Imagen'} loading="lazy" />
            )}
            {caption}
          </figure>
        );
      })}
    </div>
  );
}

function ChatMediaPart({ data }: { data?: ChatMedia[] }) {
  return <ChatMediaList items={Array.isArray(data) ? data : []} />;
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
      <MessagePrimitive.Parts
        components={{ Text: ChatText, data: { by_name: { media: ChatMediaPart } } }}
      />
    </MessagePrimitive.Root>
  );
}

function Composer({ disabled }: { disabled?: boolean }) {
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
  loading = false,
  onClose,
  onRestart,
}: ChatPanelProps) {
  const accent = isHex(data.color ?? '') ? (data.color as string) : '#2456e6';
  const ink = textOn(accent);
  const title = data.title || 'Chat';
  const privacy = safeHttp(data.privacy_url);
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

        {loading ? (
          <div className="chat-loading" role="status" aria-live="polite">
            <div className="chat-loading-ring" aria-hidden="true" />
            <p className="chat-loading-text">Cargando…</p>
          </div>
        ) : (
          <ThreadPrimitive.Root className="chat-thread">
            <ThreadPrimitive.Viewport className="chat-viewport" autoScroll>
              <ThreadPrimitive.Messages components={{ UserMessage, AssistantMessage }} />
            </ThreadPrimitive.Viewport>
          </ThreadPrimitive.Root>
        )}
        {running && !loading ? (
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

        {privacy ? (
          <footer className="chat-foot">
            <a href={privacy} target="_blank" rel="noopener noreferrer">
              Privacidad
            </a>
          </footer>
        ) : null}
      </div>
    </AssistantRuntimeProvider>
  );
}
