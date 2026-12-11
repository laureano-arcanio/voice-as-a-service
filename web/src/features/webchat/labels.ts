import type { WebChatStatus } from './api';

/** Estado del chat web: en curso (mensaje en 5 min), inactiva (abierta) o cerrada. */
export const WEB_CHAT_STATUS: Record<WebChatStatus, { label: string; color: string }> = {
  active: { label: 'En curso', color: 'green' },
  idle: { label: 'Inactiva', color: 'yellow' },
  closed: { label: 'Cerrada', color: 'gray' },
};

/** Cuántos datos tomó el agente (conversations.conversion). */
export const CONVERSION: Record<string, { label: string; color: string }> = {
  complete: { label: 'Completos', color: 'green' },
  partial: { label: 'Parciales', color: 'yellow' },
  empty: { label: 'Vacíos', color: 'gray' },
};

/** Por qué se cerró. */
export const CLOSE_REASON: Record<string, string> = {
  idle: 'Sin mensajes por 30 min',
  limit: 'Se agotó el límite del plan',
  widget_off: 'Se pausó o borró el chat',
};
