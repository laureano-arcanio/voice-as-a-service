import type { Billing, Plan } from '@/api/types';
import { formatDate, formatNumber } from '@/lib/format';

/** Fecha de la API (YYYY-MM-DD) sin pasar por UTC: 9/11/2026. */
export function formatDay(day: string | null | undefined): string {
  return formatDate(day ? `${day}T12:00:00` : null);
}

/** "300 minutos entrantes por mes", o "Minutos entrantes sin límite". */
function amount(
  v: number | null | undefined,
  one: string,
  many: string,
  unlimited: string,
  suffix = '',
): string {
  if (v == null) return unlimited;
  return `${formatNumber(v, 0)} ${v === 1 ? one : many}${suffix}`;
}

/** Minutos de síntesis y transcripción por mes del plan (null = sin límite, 0 = no incluido). */
type PlanInference = { api_tts_minutes?: number | null; api_stt_minutes?: number | null };

/** Lo que incluye un plan, en una lista corta para el cliente. */
export function planFeatures(p: Plan & PlanInference): string[] {
  const out: string[] = [];
  // Lo que vale 0 el plan no lo incluye: no se lista.
  if (p.unified_minutes) {
    if (p.call_minutes !== 0)
      out.push(
        amount(
          p.call_minutes,
          'minuto del plan',
          'minutos del plan',
          'Minutos del plan sin límite',
          ' por mes',
        ),
      );
  } else {
    if (p.inbound_minutes !== 0)
      out.push(
        amount(
          p.inbound_minutes,
          'minuto entrante',
          'minutos entrantes',
          'Minutos entrantes sin límite',
          ' por mes',
        ),
      );
    if (p.outbound_minutes !== 0)
      out.push(
        amount(
          p.outbound_minutes,
          'minuto saliente',
          'minutos salientes',
          'Minutos salientes sin límite',
          ' por mes',
        ),
      );
  }
  out.push(
    amount(p.max_concurrent_calls, 'llamada', 'llamadas', 'Llamadas simultáneas sin límite', ' a la vez'),
  );
  if (p.max_phone_numbers !== 0)
    out.push(amount(p.max_phone_numbers, 'número de teléfono', 'números de teléfono', 'Números sin límite'));
  // Síntesis y transcripción (Estudio y API): grupo aparte de las llamadas.
  if (p.api_tts_minutes !== 0 && p.api_tts_minutes !== undefined)
    out.push(
      amount(
        p.api_tts_minutes,
        'minuto de texto a voz',
        'minutos de texto a voz',
        'Texto a voz sin límite',
        ' por mes',
      ),
    );
  if (p.api_stt_minutes !== 0 && p.api_stt_minutes !== undefined)
    out.push(
      amount(
        p.api_stt_minutes,
        'minuto de transcripción',
        'minutos de transcripción',
        'Transcripción sin límite',
        ' por mes',
      ),
    );
  if (p.api_rate_limit !== 0) out.push('Acceso a la API');
  // Chat web: 0 o ausente = no incluido, no se lista.
  if (p.max_web_widgets !== undefined && p.max_web_widgets !== 0) {
    const sites =
      p.max_web_widgets == null
        ? 'Chat web sin límite de sitios'
        : `Chat web en ${formatNumber(p.max_web_widgets, 0)} ${p.max_web_widgets === 1 ? 'sitio' : 'sitios'}`;
    out.push(
      p.web_chat_conversations_month == null
        ? sites
        : `${sites}, ${formatNumber(p.web_chat_conversations_month, 0)} conversaciones por mes`,
    );
  }
  const channels = p.campaign_channels ?? [];
  if (channels.length && p.max_campaigns_per_month !== 0) {
    const names = channels.map((c) => (c === 'whatsapp' ? 'WhatsApp' : 'llamadas')).join(' y ');
    out.push(
      p.max_campaigns_per_month == null
        ? `Campañas por ${names}`
        : `${amount(p.max_campaigns_per_month, 'campaña', 'campañas', '', ' por mes')} por ${names}`,
    );
    if (p.campaign_followup) out.push('Seguimiento por WhatsApp a quien no atiende');
  }
  return out;
}

export function hasFiscal(billing: Billing): boolean {
  return !!(billing.fiscal.legal_name && billing.fiscal.tax_id && billing.fiscal.tax_condition);
}

/** Pagina del pago con tarjeta. Navegacion completa: su CSP permite el SDK de Mercado Pago (app/api/http.py). */
export function checkoutUrl(tierId: string): string {
  return `/plan/pagar?${new URLSearchParams({ tier: tierId })}`;
}
