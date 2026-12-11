// Bienvenida del chat: es el `opening` que renderiza el server con el primer mensaje del agente.
// Al crear la sesion, la apertura guardada reemplaza a la de la pagina (puede ser "").
import type { ThreadMessageLike } from '@assistant-ui/react';

const WELCOME_ID = 'welcome';

function welcome(text: string): ThreadMessageLike {
  return {
    id: WELCOME_ID,
    role: 'assistant',
    content: [{ type: 'text', text }],
    status: { type: 'complete', reason: 'stop' },
  };
}

export function welcomeMessages(opening?: string): ThreadMessageLike[] {
  const text = (opening ?? '').trim();
  return text ? [welcome(text)] : [];
}

/** Reemplaza la bienvenida por la apertura guardada; sin campo (backend viejo) no toca nada. */
export function replaceOpening(messages: ThreadMessageLike[], opening?: string): ThreadMessageLike[] {
  if (typeof opening !== 'string') return messages;
  const rest = messages.filter((message) => message.id !== WELCOME_ID);
  const text = opening.trim();
  return text ? [welcome(text), ...rest] : rest;
}
