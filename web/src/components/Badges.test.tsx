import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { MantineProvider } from '@mantine/core';
import { endReasonLabel, isUnanswered } from '@/lib/labels';
import { CallStatusBadge, OriginBadge, ViaBadge } from './Badges';

const view = (ui: React.ReactElement) => render(<MantineProvider>{ui}</MantineProvider>);

describe('CallStatusBadge', () => {
  it('una fallida que no atendieron o dio ocupado se marca "No atendida"', () => {
    view(<CallStatusBadge status="fallida" endedReason="no_answer" />);
    expect(screen.getByText('No atendida')).toBeInTheDocument();
    expect(isUnanswered({ status: 'fallida', ended_reason: 'busy' })).toBe(true);
  });

  it('otra fallida sigue siendo "Fallida"; una finalizada no se marca', () => {
    view(<CallStatusBadge status="fallida" endedReason="sip_call_failed" />);
    expect(screen.getByText('Fallida')).toBeInTheDocument();
    expect(isUnanswered({ status: 'finalizada', ended_reason: 'no_answer' })).toBe(false);
  });

  it('una finalizada dice quién cortó: el cliente, el equipo, el agente o el sistema', () => {
    const cases = [
      ['customer_hangup', 'Finalizada por el destinatario'],
      ['person_hangup', 'Finalizada por el equipo'],
      ['hangup_by_user', 'Finalizada por el equipo'],
      ['completed', 'Finalizada por el agente'],
      ['off_topic', 'Finalizada por el agente'],
      ['max_duration', 'Finalizada por el sistema'],
      ['no_response', 'Finalizada por el sistema'],
    ] as const;
    for (const [reason, label] of cases) {
      const { unmount } = view(<CallStatusBadge status="finalizada" endedReason={reason} />);
      expect(screen.getByText(label)).toBeInTheDocument();
      unmount();
    }
  });

  it('el corte por silencio se etiqueta "Sin respuesta" (detalle y reportes)', () => {
    expect(endReasonLabel('no_response')).toBe('Sin respuesta');
  });

  it('una finalizada sin motivo conocido (llamadas viejas) sigue siendo "Finalizada"', () => {
    view(<CallStatusBadge status="finalizada" endedReason="" />);
    expect(screen.getByText('Finalizada')).toBeInTheDocument();
  });
});

describe('ViaBadge', () => {
  it('whatsapp_qr se marca "WhatsApp (QR)"; sin via no muestra nada', () => {
    const a = view(<ViaBadge via="whatsapp_qr" />);
    expect(screen.getByText('WhatsApp (QR)')).toBeInTheDocument();
    a.unmount();
    const b = view(<OriginBadge mode="entrante" via="whatsapp_qr" />);
    expect(screen.getByText('WhatsApp (QR)')).toBeInTheDocument();
    b.unmount();
    view(<ViaBadge via={null} />);
    expect(screen.queryByText('WhatsApp (QR)')).toBeNull();
  });

  it('los motivos de las llamadas de WhatsApp por QR están traducidos', () => {
    for (const r of ['wa_missed', 'wa_ended_elsewhere', 'wa_accept_failed', 'wa_not_active', 'wa_bridge_failed', 'wa_shutdown', 'wa_qr_busy', 'wa_qr_capacity']) {
      expect(endReasonLabel(r)).not.toBe(r);
    }
    expect(endReasonLabel('blocked_number')).toBe('Número bloqueado');
  });
});
