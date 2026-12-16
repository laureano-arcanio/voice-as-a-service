import { describe, expect, it } from 'vitest';
import { ApiError } from '@/api/errors';
import { waQrError, waStatusReason } from './labels';

describe('waStatusReason', () => {
  it('traduce la inactividad de Meta', () => {
    expect(waStatusReason('account_update PARTNER_REMOVED PRIMARY_INACTIVITY')).toContain(
      'dejó de abrirse en el teléfono',
    );
    expect(waStatusReason('account_update PARTNER_REMOVED COMPANION_INACTIVITY')).toContain(
      'app de WhatsApp Business',
    );
  });

  it('traduce los motivos de una cuenta QR', () => {
    expect(waStatusReason('store_unreadable', 'qr')).toContain('Volvé a vincular el número');
    expect(waStatusReason('account_deactivated', 'qr')).toContain('La cuenta está desactivada');
    expect(waStatusReason('connection_lost', 'qr')).toBe(
      'Se perdió la conexión con WhatsApp; se reconecta sola',
    );
    expect(waStatusReason('start_failed', 'qr')).toContain('Probá de nuevo en unos minutos');
    expect(waStatusReason('start_failed', 'qr')).not.toContain('vincular');
    expect(waStatusReason('cliente inactivo', 'qr')).toContain('La cuenta del cliente está inactiva');
    expect(waStatusReason('plan sin WhatsApp', 'qr')).toContain('no incluye WhatsApp');
    expect(waStatusReason('plan sin WhatsApp por QR', 'qr')).toContain('no incluye WhatsApp por QR');
  });

  it('deja el resto como vino', () => {
    expect(waStatusReason('token_invalid code=190')).toBe('token_invalid code=190');
    expect(waStatusReason(null)).toBeNull();
  });
});

describe('waQrError', () => {
  it('explica los 429 y 409 en lenguaje del cliente', () => {
    expect(waQrError(new ApiError(429, 'cupo', 'whatsapp_qr_limit'))).toContain('todas las cuentas');
    expect(waQrError(new ApiError(429, 'plan', 'whatsapp_qr_not_in_plan'))).toContain('no incluye WhatsApp por QR');
    expect(waQrError(new ApiError(429, 'plan', 'whatsapp_not_in_plan'))).toBe('Tu plan no incluye WhatsApp.');
    expect(waQrError(new ApiError(429, 'tope', 'wa_qr_capacity'))).toContain('No hay cupo');
    expect(waQrError(new ApiError(409, 'inactiva', 'account_inactive'))).toContain('está desactivada');
    expect(waQrError(new ApiError(409, 'cliente', 'client_inactive'))).toContain('La cuenta está inactiva');
    expect(waQrError(new ApiError(409, 'qr', 'account_is_qr'))).toContain('no se administran con la API de Meta');
  });
});
