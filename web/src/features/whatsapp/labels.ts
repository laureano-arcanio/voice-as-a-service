import { ApiError, errorMessage } from '@/api/errors';
import type { Label } from '@/lib/labels';

export const WA_STATUS: Record<string, Label> = {
  connected: { label: 'Conectado', color: 'green' },
  pending: { label: 'Pendiente', color: 'yellow' },
  disconnected: { label: 'Desconectado', color: 'red' },
};

export const WA_STATUS_HELP: Record<string, string> = {
  connected: 'Recibe y responde mensajes.',
  pending: 'Falta suscribir o registrar el número en Meta: usá "Reintentar registro".',
  disconnected: 'Meta rechazó el token o se quitó el acceso. Volvé a conectar con "Conectar WhatsApp".',
};

/** Ayuda de estado de una cuenta QR (no oficial). */
export const WA_QR_STATUS_HELP: Record<string, string> = {
  connected: 'Recibe y responde mensajes.',
  pending: 'Vinculá el número con el QR o un código desde "Ver QR".',
  disconnected: 'La vinculación no está activa.',
};

/** Motivos de estado de una cuenta QR (sidecar wa-qr). */
export const WA_QR_REASON: Record<string, string> = {
  wa_qr_unavailable: 'El servicio de WhatsApp por QR no responde. Probá "Volver a vincular" en unos minutos.',
  numero_ya_conectado: 'Ese número ya está conectado en otra cuenta de Atentina.',
  logged_out: 'El número se desvinculó desde el celular.',
  qr_timeout: 'El QR venció sin escanearse.',
  connection_replaced: 'Otra sesión reemplazó esta vinculación.',
  forbidden: 'WhatsApp bloqueó esta sesión.',
  multidevice_mismatch: 'La sesión de WhatsApp no es compatible.',
  connection_lost: 'Se perdió la conexión con WhatsApp; se reconecta sola',
  start_failed: 'No se pudo iniciar la sesión en el servicio de QR. Probá de nuevo en unos minutos.',
  session_not_found: 'No hay una sesión activa en el servicio de QR. Generá otro QR.',
  store_unreadable: 'No se pudo leer la sesión guardada de WhatsApp. Volvé a vincular el número.',
  account_deactivated: 'La cuenta está desactivada. Activala para volver a vincularla.',
  'cliente inactivo': 'La cuenta del cliente está inactiva.',
  'plan sin WhatsApp': 'El plan actual no incluye WhatsApp.',
  'plan sin WhatsApp por QR': 'El plan actual no incluye WhatsApp por QR (no oficial).',
};

const WA_QR_ERRORS: Record<string, string> = {
  whatsapp_qr_not_in_plan: 'Tu plan no incluye WhatsApp por QR (no oficial). Pedile a Atentina que lo agregue.',
  whatsapp_not_in_plan: 'Tu plan no incluye WhatsApp.',
  client_inactive: 'La cuenta está inactiva: escribinos para reactivarla.',
  whatsapp_qr_limit: 'Ya tenés todas las cuentas de WhatsApp por QR que permite tu plan. Desactivá una o pedí más cupo.',
  wa_qr_capacity: 'No hay cupo para vincular más números por WhatsApp por QR en este momento. Probá más tarde.',
  rate_limited: 'Hiciste demasiados intentos de vinculación de WhatsApp por QR. Probá de nuevo en una hora.',
  account_inactive: 'La cuenta está desactivada: activala antes de vincularla.',
  account_is_qr: 'Las cuentas de WhatsApp por QR (no oficial) no se administran con la API de Meta.',
  numero_en_qr: 'Ese número ya está conectado por WhatsApp por QR: desactivalo antes de conectarlo con la API de Meta.',
  qr_not_ready: 'El QR todavía no está listo para pedir el código. Esperá a que aparezca y probá de nuevo.',
  wa_qr_risk_required: 'Marcá la casilla del aviso de riesgo para crear la cuenta.',
};

/** Errores 429 y 409 de WhatsApp por QR en lenguaje del cliente. El resto, el de la API. */
export function waQrError(e: unknown): string {
  if (e instanceof ApiError && e.code && WA_QR_ERRORS[e.code]) return WA_QR_ERRORS[e.code];
  return errorMessage(e);
}

/** Quién atiende el número (coexistencia): el agente o el dueño desde su app. */
export const WA_ATTENDANCE: Record<string, Label> = {
  agent: { label: 'Agente', color: 'blue' },
  owner: { label: 'Dueño', color: 'grape' },
};

/** Motivos de baja de Meta en status_reason (account_update PARTNER_REMOVED <motivo>). */
export const WA_INACTIVITY: Record<string, string> = {
  PRIMARY_INACTIVITY: 'el número dejó de abrirse en el teléfono por unos 14 días',
  COMPANION_INACTIVITY: 'la app de WhatsApp Business del teléfono dejó de estar activa',
};

export function waStatusReason(reason: string | null | undefined, source?: string | null): string | null {
  if (!reason) return null;
  if (source === 'qr') return WA_QR_REASON[reason] ?? reason;
  const why = Object.entries(WA_INACTIVITY).find(([code]) => reason.includes(code))?.[1];
  return why
    ? `Meta desconectó el número porque ${why}. Volvé a conectarlo con "Conectar WhatsApp".`
    : reason;
}

/** quality_rating de Meta. */
export const WA_QUALITY: Record<string, Label> = {
  GREEN: { label: 'Alta', color: 'green' },
  YELLOW: { label: 'Media', color: 'yellow' },
  RED: { label: 'Baja', color: 'red' },
  NA: { label: 'Sin datos', color: 'gray' },
  UNKNOWN: { label: 'Sin datos', color: 'gray' },
};

export const WA_SOURCE: Record<string, string> = {
  manual: 'Alta manual',
  embedded_signup: 'Conectado por el cliente',
  own_app: 'App propia de Meta',
  coexistence: 'Coexistencia (app de WhatsApp Business)',
  qr: 'No oficial (QR)',
};

export const TEMPLATE_STATUS: Record<string, Label> = {
  APPROVED: { label: 'Aprobada', color: 'green' },
  PENDING: { label: 'En revisión', color: 'yellow' },
  IN_APPEAL: { label: 'En apelación', color: 'yellow' },
  REJECTED: { label: 'Rechazada', color: 'red' },
  PAUSED: { label: 'Pausada', color: 'yellow' },
  DISABLED: { label: 'Deshabilitada', color: 'gray' },
  // Borrada con envíos sin entregar: Meta la reintenta hasta 30 días.
  PENDING_DELETION: { label: 'Borrado pendiente', color: 'gray' },
};

export const TEMPLATE_CATEGORY: Record<string, string> = {
  UTILITY: 'Utilidad',
  MARKETING: 'Marketing',
  AUTHENTICATION: 'Autenticación',
};

/** WhatsApp Manager: ahí el cliente carga su medio de pago (Meta le cobra los mensajes). */
export const WA_MANAGER_URL = 'https://business.facebook.com/wa/manage/home/';
