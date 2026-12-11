import { screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Billing } from '@/api/types';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { planFeatures } from './format';
import { PlanPage } from './PlanPage';

const PLAN = {
  id: 't-suc',
  name: 'Sucursal',
  description: '',
  price_ars: 99000,
  max_concurrent_calls: 3,
  inbound_minutes: 1200,
  outbound_minutes: null,
  max_phone_numbers: 3,
  api_rate_limit: 0,
};

const FREE: Billing = {
  tier: { id: 't-free', name: 'Free' },
  tier_price_ars: 0,
  subscription: null,
  plans: [PLAN],
  methods: ['transfer'],
  mp_public_key: null,
  fiscal: { legal_name: 'Acme SA', tax_id: '30712345678', tax_condition: 'ri' },
  bank: [
    { label: 'Titular', value: 'Atentina' },
    { label: 'Alias', value: 'atentina.pagos' },
  ],
  support_email: 'hola@atentina.com.ar',
  payments: [],
  suspended_numbers: [],
};

const PENDING: Billing = {
  ...FREE,
  subscription: {
    id: 's-1',
    tier: { id: 't-suc', name: 'Sucursal' },
    pending_tier: null,
    method: 'transfer',
    status: 'pending',
    current_period_end: null,
    grace_until: null,
    cancel_at_period_end: false,
    amount_due: 99000,
    created_at: '2026-10-09T12:00:00Z',
  },
};

function mockApi(billing: Billing, after: Billing = billing) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(String(input));
      const path = new URL(req.url).pathname;
      calls.push({ method: req.method, path, body: req.method === 'GET' ? null : await req.clone().json() });
      return jsonResponse(req.method === 'GET' ? billing : after);
    }),
  );
  return calls;
}

describe('PlanPage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('pide un plan por transferencia y muestra los datos para pagar', async () => {
    const calls = mockApi(FREE, PENDING);
    renderWithProviders(<PlanPage />, { me: CLIENT_USER });
    expect(await screen.findByText('Gratis')).toBeInTheDocument();
    expect(screen.getByText('$ 99.000')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Elegir este plan' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Pedir el plan' }));
    expect(await within(dialog).findByText('atentina.pagos')).toBeInTheDocument();
    expect(calls.find((c) => c.method === 'POST')).toEqual({
      method: 'POST',
      path: '/api/v1/clients/c-1/billing/subscribe',
      body: { tier_id: 't-suc', method: 'transfer', card_token_id: null },
    });
  });

  it('en soporte (admin como el cliente) el plan y los datos fiscales son de solo lectura', async () => {
    mockApi(FREE);
    renderWithProviders(<PlanPage />, { me: { ...CLIENT_USER, support: true } });
    expect(await screen.findByText(/su plan y sus cobros son de solo lectura/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Elegir este plan' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Guardar datos' })).toBeDisabled();
    expect(screen.getByLabelText('CUIT')).toBeDisabled();
  });

  it('sin datos fiscales los pide antes del plan', async () => {
    mockApi({ ...FREE, fiscal: { legal_name: '', tax_id: '', tax_condition: '' } });
    renderWithProviders(<PlanPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir este plan' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('button', { name: 'Continuar' })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Continuar' }));
    expect(await within(dialog).findByText('El CUIT tiene 11 números')).toBeInTheDocument();
  });

  it('con Mercado Pago ofrece pagar con tarjeta o por transferencia', async () => {
    mockApi({ ...FREE, methods: ['mercadopago', 'transfer'], mp_public_key: 'TEST-pk' });
    renderWithProviders(<PlanPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Elegir este plan' }));
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByRole('button', { name: 'Pagar con tarjeta (débito automático)' }),
    ).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Pagar por transferencia' }));
    expect(within(dialog).getByRole('button', { name: 'Pedir el plan' })).toBeInTheDocument();
  });

  it('con débito automático activo muestra el próximo débito y cambia de plan sin tarjeta', async () => {
    const calls = mockApi({
      ...FREE,
      tier: { id: 't-mos', name: 'Mostrador' },
      tier_price_ars: 29000,
      methods: ['mercadopago', 'transfer'],
      mp_public_key: 'TEST-pk',
      subscription: {
        ...PENDING.subscription!,
        tier: { id: 't-mos', name: 'Mostrador' },
        method: 'mercadopago',
        status: 'active',
        current_period_end: '2026-11-10',
        amount_due: 29000,
      },
    });
    renderWithProviders(<PlanPage />, { me: CLIENT_USER });
    expect(await screen.findByText(/Débito automático con tarjeta/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Elegir este plan' }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cambiar de plan' }));
    await vi.waitFor(() =>
      expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
        tier_id: 't-suc',
        method: 'mercadopago',
        card_token_id: null,
      }),
    );
  });

  it('con un pedido pendiente muestra cómo pagarlo', async () => {
    mockApi(PENDING);
    renderWithProviders(<PlanPage />, { me: CLIENT_USER });
    expect(await screen.findByText('Pediste el plan Sucursal')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Pedido' })).toBeDisabled();
  });
});

describe('planFeatures', () => {
  it('unificado: un solo ítem de minutos del plan', () => {
    expect(
      planFeatures({
        ...PLAN,
        unified_minutes: true,
        call_minutes: 1200,
        inbound_minutes: 0,
        outbound_minutes: 0,
      }),
    ).toEqual(['1.200 minutos del plan por mes', '3 llamadas a la vez', '3 números de teléfono']);
  });

  it('dice sin límite y omite lo que el plan no incluye', () => {
    expect(planFeatures(PLAN)).toEqual([
      '1.200 minutos entrantes por mes',
      'Minutos salientes sin límite',
      '3 llamadas a la vez',
      '3 números de teléfono',
    ]);
    expect(
      planFeatures({
        ...PLAN,
        outbound_minutes: 0,
        max_phone_numbers: 0,
        max_concurrent_calls: 1,
        api_rate_limit: 10,
      }),
    ).toEqual(['1.200 minutos entrantes por mes', '1 llamada a la vez', 'Acceso a la API']);
  });

  it('lista síntesis y transcripción aparte de las llamadas, con sin límite y omitidas si valen 0', () => {
    const plan = { ...PLAN, outbound_minutes: 0, max_phone_numbers: 0, max_concurrent_calls: 1 };
    expect(planFeatures({ ...plan, api_tts_minutes: 500, api_stt_minutes: 1 })).toEqual([
      '1.200 minutos entrantes por mes',
      '1 llamada a la vez',
      '500 minutos de texto a voz por mes',
      '1 minuto de transcripción por mes',
    ]);
    expect(planFeatures({ ...plan, api_tts_minutes: null, api_stt_minutes: 0 })).toEqual([
      '1.200 minutos entrantes por mes',
      '1 llamada a la vez',
      'Texto a voz sin límite',
    ]);
    // Entre los minutos entrantes y salientes no va nada: las líneas del Estudio vienen después de las llamadas.
    const all = planFeatures({ ...PLAN, api_tts_minutes: 20, api_stt_minutes: 20 });
    expect(all.indexOf('3 números de teléfono')).toBeLessThan(
      all.indexOf('20 minutos de texto a voz por mes'),
    );
    expect(all.indexOf('Minutos salientes sin límite')).toBe(1);
  });

  it('lista las campañas del plan con sus canales y el seguimiento', () => {
    const base = { ...PLAN, outbound_minutes: 0, max_phone_numbers: 0 };
    expect(
      planFeatures({
        ...base,
        campaign_channels: ['whatsapp', 'voice'],
        max_campaigns_per_month: 5,
        campaign_followup: true,
      }),
    ).toEqual([
      '1.200 minutos entrantes por mes',
      '3 llamadas a la vez',
      '5 campañas por mes por WhatsApp y llamadas',
      'Seguimiento por WhatsApp a quien no atiende',
    ]);
    expect(planFeatures({ ...base, campaign_channels: ['voice'] })).toContain('Campañas por llamadas');
    expect(planFeatures({ ...base, campaign_channels: ['voice'], max_campaigns_per_month: 0 })).toHaveLength(
      2,
    );
  });

  it('lista el chat web con sus sitios y conversaciones, y lo omite si no lo incluye', () => {
    const base = { ...PLAN, outbound_minutes: 0, max_phone_numbers: 0 };
    expect(
      planFeatures({ ...base, max_web_widgets: 1, web_chat_conversations_month: 30 }),
    ).toContain('Chat web en 1 sitio, 30 conversaciones por mes');
    expect(
      planFeatures({ ...base, max_web_widgets: null, web_chat_conversations_month: null }),
    ).toContain('Chat web sin límite de sitios');
    expect(
      planFeatures({ ...base, max_web_widgets: 0, web_chat_conversations_month: 0 }),
    ).not.toContainEqual(expect.stringContaining('Chat web'));
  });
});
