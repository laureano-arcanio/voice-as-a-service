/** Etiquetas de Mensajes (docs/features/WHATSAPP.md): propósito, tipo, estado y motivo de un envío que no llegó a Meta. */

export const PURPOSE: Record<string, string> = {
  aviso: 'Aviso de derivación',
  complemento: 'Aviso de llamada derivada',
  rotacion: 'Pedido de derivación',
  acuse: 'Derivación aceptada',
  contacto: 'Datos del contacto',
  respuesta: 'Respuesta al operador',
  reenvio: 'Reenvío al operador',
  campana: 'Campaña',
  seguimiento: 'Seguimiento de campaña',
  api: 'Envío por API',
};

/** Respaldo cuando la fila no tiene propósito (envíos viejos o sin detalle). */
export const TYPE: Record<string, string> = {
  chat: 'Chat',
  team_notice: 'Aviso al equipo',
  team_relay: 'Reenvío al operador',
  template: 'Plantilla',
  app: 'Escrito desde la app',
  other: 'Otro',
};

/** Estado de un chat o de un saliente: etiqueta y color del badge. */
export const STATUS: Record<string, { label: string; color: string }> = {
  active: { label: 'Activa', color: 'green' },
  closed: { label: 'Cerrada', color: 'gray' },
  sent: { label: 'Enviado', color: 'blue' },
  delivered: { label: 'Entregado', color: 'teal' },
  read: { label: 'Leído', color: 'teal' },
  failed: { label: 'Falló', color: 'red' },
  not_sent: { label: 'No enviado', color: 'orange' },
};

/** Por qué un envío no llegó a Meta (`error.reason`). */
export const NOT_SENT_REASON: Record<string, string> = {
  no_template: 'El área no tiene una plantilla de aviso',
  account_missing: 'No hay un número de WhatsApp para enviar',
  account_other_client: 'El número de WhatsApp es de otro cliente',
  account_inactive: 'El número de WhatsApp está inactivo',
  account_disconnected: 'El número de WhatsApp está desconectado',
  client_inactive: 'El cliente está inactivo',
  whatsapp_not_in_plan: 'El plan no incluye WhatsApp',
  optout: 'El contacto pidió la baja de WhatsApp',
  token_key_missing: 'Falta la clave para usar el token de WhatsApp',
  token_rejected: 'Meta rechazó el token del número',
  area_missing: 'El área ya no existe',
  no_members: 'El área no tiene personas para avisar',
  internal: 'Error interno',
};

export const typeLabel = (type: string) => TYPE[type] ?? TYPE.other;

export const kindLabel = (m: { purpose: string | null; type: string }) =>
  (m.purpose && PURPOSE[m.purpose]) || typeLabel(m.type);

/** Texto del error de un saliente: el de Meta (código y mensaje) o el motivo en español. */
export function errorText(
  err: Record<string, unknown> | null | undefined,
  metaText: (e: Record<string, unknown>) => string,
) {
  if (!err) return '';
  if (typeof err.reason === 'string' && err.code == null) return NOT_SENT_REASON[err.reason] ?? err.reason;
  return metaText(err);
}

/** Teléfono como en Conversaciones: con "+" (el `wa_id` de WhatsApp viene solo con dígitos). */
export const phoneText = (n: string) => (/^\d+$/.test(n) ? `+${n}` : n);
