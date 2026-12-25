import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Me, WaAccount, WaConfig } from '@/api/types';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { notifyError } from '@/lib/notify';
import { WhatsAppPage } from './WhatsAppPage';

vi.mock('@/lib/notify', async (orig) => ({
  ...(await orig<typeof import('@/lib/notify')>()),
  notifyError: vi.fn(),
}));

const ACCOUNT: WaAccount = {
  id: 'wa-1',
  client_id: 'c-1',
  client_name: 'Acme',
  agent_id: 'ag-1',
  agent_name: 'Turnos',
  phone_number_id: '111',
  waba_id: '222',
  business_id: null,
  display_phone_number: '+54 351 555 0000',
  name: 'Acme',
  has_token: true,
  has_pin: true,
  active: true,
  attendance: 'agent',
  on_biz_app: null,
  status: 'disconnected',
  status_reason: 'token_invalid code=190',
  status_changed_at: null,
  quality_rating: 'GREEN',
  messaging_limit: 'TIER_1K',
  source: 'embedded_signup',
  routes: [],
  created_at: '2026-10-01T12:00:00Z',
  updated_at: '2026-10-01T12:00:00Z',
};

const QR_ACCOUNT: WaAccount = {
  ...ACCOUNT,
  id: 'wa-qr-1',
  phone_number_id: `qr${'a'.repeat(30)}`,
  waba_id: '',
  business_id: null,
  display_phone_number: '',
  name: 'Ventas QR',
  has_token: false,
  has_pin: false,
  status: 'pending',
  status_reason: null,
  quality_rating: null,
  messaging_limit: null,
  source: 'qr',
};

const SUPPORT: Me = { ...CLIENT_USER, support: true };

const ENABLED: WaConfig = {
  enabled: true,
  reason: null,
  app_id: '2192489028351511',
  config_id: '999',
  graph_version: 'v25.0',
  sdk_locale: 'es_LA',
  qr_risk_url: 'https://atentina.com.ar/whatsapp_qr/2026-12-15',
  qr_risk_statement:
    'Acepto los riesgos de vincular un número por WhatsApp por QR (no oficial): WhatsApp puede bloquear el número o cerrar la cuenta sin apelación.',
};

const PLAN_FEATURES = (qr: boolean, reason: string | null = null) => ({
  client_id: 'c-1',
  tier_name: 'Free',
  free: true,
  features: {
    whatsapp: { enabled: true, reason: null },
    whatsapp_qr: { enabled: qr, reason },
  },
});

type Route = (url: URL, init: Request) => Response | Promise<Response>;

function mockApi(routes: Record<string, Route>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL) => {
    const req = input instanceof Request ? input : new Request(input);
    const url = new URL(req.url);
    const text = req.method === 'GET' ? '' : await req.clone().text();
    calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null });
    const route = routes[`${req.method} ${url.pathname}`];
    return route ? route(url, req) : jsonResponse({ detail: 'no mock' }, 404);
  });
  vi.stubGlobal('fetch', fn);
  return calls;
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.FB;
});

/**
 * Abre el menú de acciones de la cuenta y devuelve el ítem. En jsdom no hay layout: según cuándo calcula Floating UI
 * la posición, el menú puede quedar con `display: none` (la cuenta da el botón por "oculto", hideDetached) aunque
 * esté abierto, así que el ítem se busca también entre los ocultos.
 */
async function actionItem(user: { click: (el: Element) => Promise<void> }, item: RegExp) {
  await user.click(await screen.findByRole('button', { name: /Acciones de \+54 351 555 0000/ }));
  return screen.findByRole('menuitem', { name: item, hidden: true });
}

describe('WhatsAppPage', () => {
  it('cliente: sin alta manual ni Embedded Signup apagado (oculto); conectar con mi app de Meta', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT]),
      'GET /api/v1/whatsapp/config': () =>
        jsonResponse({ ...ENABLED, enabled: false, reason: 'Falta configurar WA_CONFIG_ID en el servidor' }),
      'GET /api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });

    expect(await screen.findByText('+54 351 555 0000')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Conectar con mi app de Meta/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Conectar WhatsApp/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Conectar por QR/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Falta configurar WA_CONFIG_ID/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Alta manual/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Cliente' })).not.toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Token' })).not.toBeInTheDocument();
    expect(screen.getByText('Desconectado')).toBeInTheDocument();
    expect(screen.getByText('TIER_1K')).toBeInTheDocument(); // limite de mensajes
    // Desconectada: no se piden las plantillas a Meta.
    expect(screen.getByText(/volvé a conectarlo para ver sus plantillas/)).toBeInTheDocument();
  });

  it('cliente: en un numero de alta manual no ofrece registro, Meta ni plantillas', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...ACCOUNT, status: 'connected', has_token: false, source: 'manual' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    expect(await actionItem(userEvent, /Desactivar/)).toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: /Reintentar registro/, hidden: true }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Releer datos/, hidden: true })).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Plantillas/, hidden: true })).not.toBeInTheDocument();
    expect(calls.some((c) => c.path.endsWith('/templates'))).toBe(false);
  });

  it('soporte: ve token y alta manual, sin columna de cliente', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([{ ...ACCOUNT, status: 'connected' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () =>
        jsonResponse([
          {
            id: 't1',
            name: 'recordatorio_turno',
            language: 'es_AR',
            category: 'UTILITY',
            status: 'REJECTED',
            rejected_reason: 'INVALID_FORMAT',
            components: [{ type: 'BODY', text: 'Hola {{1}}' }],
          },
        ]),
    });
    renderWithProviders(<WhatsAppPage />, { me: SUPPORT });
    expect(await screen.findByRole('columnheader', { name: 'Token' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Cliente' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Alta manual/ })).toBeInTheDocument();
    expect(screen.getByText('Propio')).toBeInTheDocument();
    expect(await screen.findByText('recordatorio_turno')).toBeInTheDocument();
    expect(screen.getByText('Rechazada')).toBeInTheDocument();
    expect(screen.getByText('INVALID_FORMAT')).toBeInTheDocument();
  });

  it('alta por Embedded Signup: junta codigo y FINISH y manda el signup', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'POST /api/v1/whatsapp/signup': () =>
        jsonResponse({ ...ACCOUNT, status: 'connected', status_reason: null }, 201),
    });
    let loginCb: ((r: { authResponse?: { code?: string } }) => void) | null = null;
    const init = vi.fn();
    const login = vi.fn((cb: (r: { authResponse?: { code?: string } }) => void) => {
      loginCb = cb;
    });
    window.FB = { init, login };

    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    const open = await screen.findByRole('button', { name: /Conectar WhatsApp/ });
    await waitFor(() => expect(open).not.toHaveAttribute('data-disabled'));
    await user.click(open);

    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
    await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
    const connect = within(dialog).getByRole('button', { name: /Conectar WhatsApp/ });
    await waitFor(() => expect(connect).toBeEnabled());
    await user.click(connect);

    expect(init).toHaveBeenCalledWith(expect.objectContaining({ appId: ENABLED.app_id, version: 'v25.0' }));
    expect(login).toHaveBeenCalledWith(
      expect.any(Function),
      expect.objectContaining({
        config_id: '999',
        response_type: 'code',
        override_default_response_type: true,
      }),
    );

    const finish = JSON.stringify({
      type: 'WA_EMBEDDED_SIGNUP',
      event: 'FINISH',
      data: { phone_number_id: '111', waba_id: '222', business_id: '333' },
    });
    act(() => {
      // Un origen falso se ignora; el de Facebook cuenta.
      window.dispatchEvent(new MessageEvent('message', { origin: 'https://evilfacebook.com', data: finish }));
      window.dispatchEvent(new MessageEvent('message', { origin: 'https://www.facebook.com', data: finish }));
      loginCb?.({ authResponse: { code: 'CODE123' } });
    });

    expect(await screen.findByText('Número conectado')).toBeInTheDocument();
    expect(within(dialog).getByRole('link', { name: 'WhatsApp Manager' })).toHaveAttribute(
      'href',
      'https://business.facebook.com/wa/manage/home/',
    );
    const posts = calls.filter((c) => c.method === 'POST');
    expect(posts).toHaveLength(1);
    expect(posts[0]!.body).toMatchObject({
      code: 'CODE123',
      event: 'FINISH',
      waba_id: '222',
      phone_number_id: '111',
      business_id: '333',
      agent_id: 'ag-1',
      client_id: null,
      attendance: 'agent',
      show_owner_messages: false,
      pin: null,
    });
  });

  it('edicion: el modo Dueño se pide en "Quién responde" y se manda en el PATCH', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([{ ...ACCOUNT, status: 'connected' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () => jsonResponse([]),
      'PATCH /api/v1/whatsapp/accounts/wa-1': () => jsonResponse({ ...ACCOUNT, attendance: 'owner' }),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: SUPPORT });
    await user.click(await actionItem(user, /^Editar/));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('textbox', { name: 'Quién responde' }));
    await user.click(await screen.findByRole('option', { name: 'Dueño', hidden: true }));
    await user.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PATCH')?.body).toMatchObject({ attendance: 'owner' }),
    );
  });

  it('edicion: el switch de ecos solo en coexistencia y se manda en el PATCH', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...ACCOUNT, status: 'connected', source: 'coexistence', on_biz_app: true }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () => jsonResponse([]),
      'PATCH /api/v1/whatsapp/accounts/wa-1': () => jsonResponse({ ...ACCOUNT, show_owner_messages: true }),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: SUPPORT });
    await user.click(await actionItem(user, /^Editar/));
    const dialog = await screen.findByRole('dialog');
    const sw = within(dialog).getByRole('switch', { name: /Mostrar en Mensajes/ });
    expect(sw).not.toBeChecked();
    await user.click(sw);
    await user.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PATCH')?.body).toMatchObject({ show_owner_messages: true }),
    );
  });

  it('edicion: un número sin coexistencia no ofrece el switch de ecos', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([{ ...ACCOUNT, status: 'connected' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () => jsonResponse([]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: SUPPORT });
    await user.click(await actionItem(user, /^Editar/));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByRole('switch')).toBeNull();
  });

  it('QR: "Llamadas" prende answer_calls con el PATCH; sin config.qr_calls no se ofrece', async () => {
    const qrAccount = { ...ACCOUNT, source: 'qr', status: 'connected', answer_calls: false } as WaAccount;
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([qrAccount]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true, qr_calls: true }),
      'PATCH /api/v1/whatsapp/accounts/wa-1': () => jsonResponse({ ...qrAccount, answer_calls: true }),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await actionItem(user, /^Llamadas/));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/siguen sonando en el celular/)).toBeInTheDocument();
    expect(within(dialog).getByText(/minutos entrantes/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('switch', { name: /Atender llamadas/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PATCH')?.body).toEqual({ answer_calls: true }),
    );
  });

  it('QR: sin config.qr_calls o sin ser admin del cliente no hay opción de llamadas', async () => {
    const qrAccount = { ...ACCOUNT, source: 'qr', status: 'connected' } as WaAccount;
    for (const [cfg, me] of [
      [{ ...ENABLED, qr: true, qr_calls: false }, CLIENT_USER],
      [{ ...ENABLED, qr: true, qr_calls: true }, { ...CLIENT_USER, client_role: 'user' as const }],
    ] as const) {
      mockApi({
        'GET /api/v1/whatsapp/accounts': () => jsonResponse([qrAccount]),
        'GET /api/v1/whatsapp/config': () => jsonResponse(cfg),
      });
      const user = userEvent.setup();
      const { unmount } = renderWithProviders(<WhatsAppPage />, { me });
      await user.click(await screen.findByRole('button', { name: /Acciones de \+54 351 555 0000/ }));
      await screen.findAllByRole('menuitem', { hidden: true });
      expect(screen.queryByRole('menuitem', { name: /^Llamadas/, hidden: true })).toBeNull();
      unmount();
    }
  });

  it('modo Dueño: badge en la lista y ruteo por contacto deshabilitado con el motivo', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...ACCOUNT, status: 'connected', attendance: 'owner' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () => jsonResponse([]),
    });
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    expect(await screen.findByText('Dueño')).toBeInTheDocument();
    const item = await actionItem(userEvent, /Ruteo por contacto \(no aplica en Dueño\)/);
    expect(item).toHaveAttribute('data-disabled');
  });

  it('alta en coexistencia: modo Dueño, el número sigue en la app y hay que abrirla cada 14 días', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, coexistence: true }),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'POST /api/v1/whatsapp/signup': () =>
        jsonResponse(
          { ...ACCOUNT, status: 'connected', status_reason: null, source: 'coexistence', on_biz_app: true },
          201,
        ),
    });
    let loginCb: ((r: { authResponse?: { code?: string } }) => void) | null = null;
    window.FB = {
      init: vi.fn(),
      login: vi.fn((cb: (r: { authResponse?: { code?: string } }) => void) => {
        loginCb = cb;
      }),
    };
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    const open = await screen.findByRole('button', { name: /Conectar WhatsApp/ });
    await waitFor(() => expect(open).not.toHaveAttribute('data-disabled'));
    await user.click(open);
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText(/sigue en el teléfono/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('textbox', { name: 'Quién responde' }));
    await user.click(await screen.findByRole('option', { name: 'Dueño', hidden: true }));
    await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
    await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
    await user.click(within(dialog).getByRole('switch', { name: /Mostrar en Mensajes/ }));
    const connect = within(dialog).getByRole('button', { name: /Conectar WhatsApp/ });
    await waitFor(() => expect(connect).toBeEnabled());
    await user.click(connect);
    const finish = JSON.stringify({
      type: 'WA_EMBEDDED_SIGNUP',
      event: 'FINISH_WHATSAPP_BUSINESS_APP_ONBOARDING',
      data: { messaging_account_ids: ['222'], business_id: '333' },
    });
    act(() => {
      window.dispatchEvent(new MessageEvent('message', { origin: 'https://www.facebook.com', data: finish }));
      loginCb?.({ authResponse: { code: 'CODE123' } });
    });
    expect(await screen.findByText('Número conectado')).toBeInTheDocument();
    expect(screen.getByText(/sigue funcionando en tu app/)).toBeInTheDocument();
    expect(screen.getByText(/al menos cada 14 días/)).toBeInTheDocument();
    expect(calls.find((c) => c.method === 'POST')?.body).toMatchObject({
      attendance: 'owner',
      show_owner_messages: true,
    });
  });

  it('alta cancelada en Meta: aviso y no llama a la API', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
    });
    window.FB = { init: vi.fn(), login: vi.fn() };
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    const open = await screen.findByRole('button', { name: /Conectar WhatsApp/ });
    await waitFor(() => expect(open).not.toHaveAttribute('data-disabled'));
    await user.click(open);
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
    await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
    await user.click(within(dialog).getByRole('button', { name: /Conectar WhatsApp/ }));
    act(() => {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin: 'https://www.facebook.com',
          data: JSON.stringify({
            type: 'WA_EMBEDDED_SIGNUP',
            event: 'CANCEL',
            data: { current_step: 'PHONE_NUMBER_SETUP' },
          }),
        }),
      );
    });
    expect(
      await screen.findByText(/Se canceló el alta en Meta \(paso: PHONE_NUMBER_SETUP\)/),
    ).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0);
  });
  it('app propia: guia, alta con los datos y paso final con el webhook', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, enabled: false }),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'POST /api/v1/whatsapp/accounts/own-app': () =>
        jsonResponse(
          {
            ...ACCOUNT,
            status: 'connected',
            status_reason: null,
            source: 'own_app',
            webhook_url: 'https://wa.atentina.com.ar/wa/webhook/abc123',
            verify_token: 'verif-xyz',
          },
          201,
        ),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await screen.findByRole('button', { name: /Conectar con mi app de Meta/ }));
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(/crear una app de tipo Business|creá una app de tipo Business/),
    ).toBeInTheDocument();

    await user.click(within(dialog).getByRole('button', { name: 'Conectar' }));
    expect(within(dialog).getByText('Elegí el agente')).toBeInTheDocument();
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0);

    await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
    await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
    await user.type(within(dialog).getByRole('textbox', { name: /Identificador del número/ }), '111');
    await user.type(within(dialog).getByRole('textbox', { name: /Identificador de la cuenta/ }), '222');
    await user.type(within(dialog).getByLabelText(/Token permanente/), 'EAAtoken');
    await user.type(within(dialog).getByLabelText(/Clave secreta de la app/), 'secreto');
    await user.click(within(dialog).getByRole('button', { name: 'Conectar' }));

    expect(await screen.findByText('Número conectado')).toBeInTheDocument();
    expect(within(dialog).getByText('https://wa.atentina.com.ar/wa/webhook/abc123')).toBeInTheDocument();
    expect(within(dialog).getByText('verif-xyz')).toBeInTheDocument();
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      agent_id: 'ag-1',
      phone_number_id: '111',
      waba_id: '222',
      access_token: 'EAAtoken',
      app_secret: 'secreto',
    });
  });

  it('app propia: el 409 y signup_mismatch se explican en el modal', async () => {
    let n = 0;
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, enabled: false }),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'POST /api/v1/whatsapp/accounts/own-app': () =>
        n++ === 0
          ? jsonResponse({ detail: 'ocupado' }, 409)
          : jsonResponse({ detail: 'x', code: 'signup_mismatch' }, 400),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await screen.findByRole('button', { name: /Conectar con mi app de Meta/ }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
    await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
    await user.type(within(dialog).getByRole('textbox', { name: /Identificador del número/ }), '111');
    await user.type(within(dialog).getByRole('textbox', { name: /Identificador de la cuenta/ }), '222');
    await user.type(within(dialog).getByLabelText(/Token permanente/), 'EAAtoken');
    await user.type(within(dialog).getByLabelText(/Clave secreta de la app/), 'secreto');
    await user.click(within(dialog).getByRole('button', { name: 'Conectar' }));
    expect(await within(dialog).findByText(/ya está conectado en otra cuenta/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Conectar' }));
    expect(
      await within(dialog).findByText(/no pertenece a esa cuenta de WhatsApp Business/),
    ).toBeInTheDocument();
  });

  it('cuenta con app propia: badge, datos del webhook y actualizar token', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([
          {
            ...ACCOUNT,
            status: 'connected',
            source: 'own_app',
            has_app_secret: true,
            webhook_url: 'https://wa.atentina.com.ar/wa/webhook/abc123',
            verify_token: 'verif-xyz',
          },
        ]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, enabled: false }),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () => jsonResponse([]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    expect(await screen.findByText('App propia')).toBeInTheDocument();

    await user.click(await actionItem(user, /Datos del webhook/));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('verif-xyz')).toBeInTheDocument();
  });

  it('cuenta con app propia: actualizar token precarga los identificadores', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([
          {
            ...ACCOUNT,
            status: 'connected',
            source: 'own_app',
            webhook_url: 'https://wa.atentina.com.ar/wa/webhook/abc123',
            verify_token: 'verif-xyz',
          },
        ]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, enabled: false }),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-1/templates': () => jsonResponse([]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await actionItem(user, /Actualizar token/));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('textbox', { name: /Identificador del número/ })).toHaveValue('111');
    expect(within(dialog).getByRole('textbox', { name: /Identificador de la cuenta/ })).toHaveValue('222');
  });

  it('QR: el boton no aparece sin config.qr', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: false }),
      'GET /api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    expect(await screen.findByRole('button', { name: /Conectar con mi app de Meta/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Conectar por QR/ })).not.toBeInTheDocument();
  });

  it('QR: crea la cuenta, muestra el QR, pide codigo y pasa a conectado', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const QR_PNG = 'data:image/png;base64,AAAA';
      let qrCalls = 0;
      const calls = mockApi({
        'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
        'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
        'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
        'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
        'POST /api/v1/whatsapp/accounts/qr': () => jsonResponse(QR_ACCOUNT, 201),
        'GET /api/v1/whatsapp/accounts/wa-qr-1/qr': () => {
          qrCalls += 1;
          return jsonResponse(
            qrCalls === 1
              ? { status: 'qr', qr_png: QR_PNG, pairing_code: null, phone: null, reason: null }
              : {
                  status: 'connected',
                  qr_png: null,
                  pairing_code: null,
                  phone: '5491155551234',
                  reason: null,
                },
          );
        },
        'POST /api/v1/whatsapp/accounts/wa-qr-1/qr/pairing-code': () => jsonResponse({ code: 'ABCD1234' }),
      });

      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
      await user.click(await screen.findByRole('button', { name: /Conectar por QR \(no oficial\)/ }));
      const dialog = await screen.findByRole('dialog');
      expect(within(dialog).getByText(/Usá solo un número de prueba descartable/)).toBeInTheDocument();
      await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
      await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
      await user.type(within(dialog).getByRole('textbox', { name: /Nombre/ }), 'Ventas QR');
      // Sin la casilla del aviso de riesgo, el alta está deshabilitada.
      const submit = within(dialog).getByRole('button', { name: 'Generar QR' });
      expect(submit).toBeDisabled();
      expect(within(dialog).getByRole('link', { name: 'Leer el aviso de riesgo completo' })).toHaveAttribute(
        'href',
        ENABLED.qr_risk_url,
      );
      await user.click(within(dialog).getByRole('checkbox', { name: /Acepto los riesgos/ }));
      expect(submit).toBeEnabled();
      await user.click(submit);

      const img = await within(dialog).findByRole('img', { name: 'Código QR de WhatsApp' });
      expect(img).toHaveAttribute('src', QR_PNG);
      expect(calls.find((c) => c.method === 'POST')).toMatchObject({
        path: '/api/v1/whatsapp/accounts/qr',
        body: { agent_id: 'ag-1', name: 'Ventas QR', client_id: null, accept_risk: true },
      });

      await user.click(within(dialog).getByRole('tab', { name: 'Con código' }));
      await user.type(
        within(dialog).getByRole('textbox', { name: /Teléfono del número a vincular/ }),
        '5491155551234',
      );
      await user.click(within(dialog).getByRole('button', { name: 'Pedir código' }));
      expect(await within(dialog).findByText('ABCD-1234')).toBeInTheDocument();
      expect(calls.find((c) => c.path.endsWith('/pairing-code'))?.body).toEqual({
        phone: '5491155551234',
      });

      await act(async () => {
        await vi.advanceTimersByTimeAsync(2100);
      });
      expect(await within(dialog).findByText('Número conectado')).toBeInTheDocument();
      expect(qrCalls).toBeGreaterThanOrEqual(2);
    } finally {
      vi.useRealTimers();
    }
  });

  it('QR: sin la funcion en el plan el boton queda oculto y no se muestra aviso de plan', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(false, 'Disponible en el plan Pro.')),
      'GET /api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    expect(await screen.findByRole('button', { name: /Conectar con mi app de Meta/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Conectar por QR/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Tu plan Free no incluye WhatsApp por QR/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Disponible en el plan Pro/)).not.toBeInTheDocument();
    expect(screen.queryByText('Mejorar mi plan')).not.toBeInTheDocument();
  });

  it('QR: los motivos de conexion estados se ven en la fila', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...QR_ACCOUNT, status: 'disconnected', status_reason: 'connection_lost' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.hover(await screen.findByText('Desconectado'));
    expect(
      await screen.findByText(/Se perdió la conexión con WhatsApp; se reconecta sola/),
    ).toBeInTheDocument();
  });

  it('QR: start_failed no pide volver a vincular', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...QR_ACCOUNT, status: 'disconnected', status_reason: 'start_failed' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.hover(await screen.findByText('Desconectado'));
    expect(await screen.findByText(/No se pudo iniciar la sesión en el servicio de QR/)).toBeInTheDocument();
    expect(screen.queryByText(/No se pudo iniciar la sesión.*Volver a vincular/)).not.toBeInTheDocument();
  });

  it('QR: en connection_lost Volver a vincular pide confirmacion', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...QR_ACCOUNT, status: 'disconnected', status_reason: 'connection_lost' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-qr-1/qr': () =>
        jsonResponse({
          status: 'disconnected',
          qr_png: null,
          pairing_code: null,
          phone: null,
          reason: 'connection_lost',
        }),
      'POST /api/v1/whatsapp/accounts/wa-qr-1/qr/renew': () =>
        jsonResponse({ status: 'starting', qr_png: null, pairing_code: null, phone: null, reason: null }),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await screen.findByRole('button', { name: /Acciones de Ventas QR/ }));
    await user.click(await screen.findByRole('menuitem', { name: /^Volver a vincular/, hidden: true }));
    const confirm = await screen.findByRole('dialog');
    expect(
      within(confirm).getByText(/Se borra la vinculación actual y hay que escanear otro QR/),
    ).toBeInTheDocument();
    // Cancelar no abre el QR ni renueva la sesión.
    await user.click(within(confirm).getByRole('button', { name: 'Cancelar' }));
    expect(screen.queryByRole('button', { name: 'Generar otro' })).not.toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
    // Confirmar abre la vinculación de la cuenta.
    await user.click(await screen.findByRole('button', { name: /Acciones de Ventas QR/ }));
    await user.click(await screen.findByRole('menuitem', { name: /^Volver a vincular/, hidden: true }));
    const confirm2 = await screen.findByRole('dialog');
    await user.click(within(confirm2).getByRole('button', { name: 'Volver a vincular' }));
    const dialog = await screen.findByRole('dialog');
    expect(
      await within(dialog).findByText(/Se perdió la conexión con WhatsApp; se reconecta sola/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: 'Generar otro' })).toBeInTheDocument();
  });

  it('QR: en soporte el alta esta oculta con el motivo', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: SUPPORT });
    await user.click(await screen.findByRole('button', { name: /Conectar por QR \(no oficial\)/ }));
    const dialog = await screen.findByRole('dialog');
    expect(
      within(dialog).getByText(/el alta de WhatsApp por QR \(no oficial\) es de solo lectura/),
    ).toBeInTheDocument();
    expect(within(dialog).queryByRole('textbox', { name: /Agente/ })).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Generar QR' })).not.toBeInTheDocument();
  });

  it('QR: errores 429 y 409 se explican en lenguaje del cliente', async () => {
    let attempt = 0;
    const bodies = [
      { detail: 'cupo', code: 'whatsapp_qr_limit' },
      { detail: 'inactiva', code: 'account_inactive' },
    ];
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'POST /api/v1/whatsapp/accounts/qr': () => {
        const body = bodies[attempt++]!;
        return jsonResponse(body, attempt === 1 ? 429 : 409);
      },
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await screen.findByRole('button', { name: /Conectar por QR \(no oficial\)/ }));
    const dialog = await screen.findByRole('dialog');
    await user.click(within(dialog).getByRole('textbox', { name: 'Agente que responde' }));
    await user.click(await screen.findByRole('option', { name: 'Turnos', hidden: true }));
    await user.click(within(dialog).getByRole('checkbox', { name: /Acepto los riesgos/ }));
    await user.click(within(dialog).getByRole('button', { name: 'Generar QR' }));
    expect(
      await within(dialog).findByText(/Ya tenés todas las cuentas de WhatsApp por QR/),
    ).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Generar QR' }));
    expect(
      await within(dialog).findByText(/La cuenta está desactivada: activala antes de vincularla/),
    ).toBeInTheDocument();
  });

  it('QR: motivo store_unreadable traducido al reabrir la vinculacion', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...QR_ACCOUNT, status: 'disconnected', status_reason: 'store_unreadable' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-qr-1/qr': () =>
        jsonResponse({
          status: 'disconnected',
          qr_png: null,
          pairing_code: null,
          phone: null,
          reason: 'store_unreadable',
        }),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await screen.findByRole('button', { name: /Acciones de Ventas QR/ }));
    await user.click(await screen.findByRole('menuitem', { name: /^Volver a vincular/, hidden: true }));
    const dialog = await screen.findByRole('dialog');
    expect(
      await within(dialog).findByText(/No se pudo leer la sesión guardada de WhatsApp/),
    ).toBeInTheDocument();
  });

  it('QR: insignia No oficial, sin plantillas ni registro, y Volver a vincular con QR vencido', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...QR_ACCOUNT, status: 'disconnected', status_reason: 'qr_timeout' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/plan/features': () => jsonResponse(PLAN_FEATURES(true)),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-qr-1/qr': () =>
        jsonResponse({
          status: 'disconnected',
          qr_png: null,
          pairing_code: null,
          phone: null,
          reason: 'qr_timeout',
        }),
      'POST /api/v1/whatsapp/accounts/wa-qr-1/qr/renew': () =>
        jsonResponse({ status: 'starting', qr_png: null, pairing_code: null, phone: null, reason: null }),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    expect(await screen.findByText('No oficial')).toBeInTheDocument();
    expect(screen.queryByText('App propia')).not.toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: /Acciones de Ventas QR/ }));
    await user.click(await screen.findByRole('menuitem', { name: /^Volver a vincular/, hidden: true }));
    const dialog = await screen.findByRole('dialog');
    expect(await within(dialog).findByText(/El QR venció/)).toBeInTheDocument();
    await user.click(within(dialog).getByRole('button', { name: 'Generar otro' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path.endsWith('/qr/renew'))).toBe(true),
    );
  });

  it('cuenta QR: sin plantillas ni registro en el menu', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([{ ...QR_ACCOUNT, status: 'connected', display_phone_number: '+54 351 555 1111' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse({ ...ENABLED, qr: true }),
      'GET /api/v1/agents': () => jsonResponse([{ id: 'ag-1', name: 'Turnos' }]),
      'GET /api/v1/whatsapp/accounts/wa-qr-1/templates': () => jsonResponse([]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: SUPPORT });
    expect(await screen.findByText('No oficial')).toBeInTheDocument();
    await user.click(await screen.findByRole('button', { name: /Acciones de \+54 351 555 1111/ }));
    expect(screen.queryByRole('menuitem', { name: /Plantillas/, hidden: true })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: /Reintentar registro/, hidden: true }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole('menuitem', { name: /Releer datos/, hidden: true })).not.toBeInTheDocument();
    expect(
      screen.queryByRole('menuitem', { name: /Volver a vincular/, hidden: true }),
    ).not.toBeInTheDocument();
    expect(calls.some((c) => c.path.endsWith('/templates'))).toBe(false);
  });

  it('ruteo por contacto: muestra las reglas y guarda los cambios', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse([
          {
            ...ACCOUNT,
            status: 'connected',
            has_token: false,
            source: 'manual',
            routes: [{ agent_id: 'ag-2', agent_name: 'Soporte', contacts: ['5491155551234'] }],
          },
        ]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () =>
        jsonResponse([
          { id: 'ag-1', name: 'Turnos' },
          { id: 'ag-2', name: 'Soporte' },
        ]),
      'PUT /api/v1/whatsapp/accounts/wa-1/routes': () =>
        jsonResponse([
          { agent_id: 'ag-2', agent_name: 'Soporte', contacts: ['5491155551234', '5491155559999'] },
        ]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });

    expect(await screen.findByText('1 regla por contacto')).toBeInTheDocument();
    await user.click(await actionItem(user, /Ruteo por contacto/));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByText('5491155551234')).toBeInTheDocument();
    await user.type(
      within(dialog).getByRole('textbox', { name: 'Contactos que atiende' }),
      '5491155559999{Enter}',
    );
    await user.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'PUT')?.body).toEqual([
        { agent_id: 'ag-2', contacts: ['5491155551234', '5491155559999'] },
      ]),
    );
  });
  it('archivar: confirma con el texto del origen, manda /archive y la fila desaparece', async () => {
    let archived = false;
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () =>
        jsonResponse(archived ? [] : [{ ...ACCOUNT, source: 'coexistence' }]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([]),
      'POST /api/v1/whatsapp/accounts/wa-1/archive': () => {
        archived = true;
        return new Response(null, { status: 204 });
      },
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await actionItem(user, /Archivar/));
    const dlg = await screen.findByRole('dialog');
    expect(within(dlg).getByText(/ya no se va a poder borrar, solo archivar/)).toBeInTheDocument();
    expect(within(dlg).getByText(/WhatsApp Business del celular sigue andando/)).toBeInTheDocument();
    await user.click(within(dlg).getByRole('button', { name: 'Archivar' }));
    await waitFor(() => expect(screen.queryByText('+54 351 555 0000')).not.toBeInTheDocument());
    expect(calls.filter((c) => c.path.endsWith('/archive'))).toHaveLength(1);
  });

  it('archivar: cancelar no manda pedido', async () => {
    const calls = mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([]),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await actionItem(user, /Archivar/));
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancelar' }));
    expect(calls.some((c) => c.path.endsWith('/archive'))).toBe(false);
  });

  it('archivar: un 409 account_in_use muestra el motivo del servidor', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([]),
      'POST /api/v1/whatsapp/accounts/wa-1/archive': () =>
        jsonResponse({ detail: 'El número lo usa la campaña "Promo".', code: 'account_in_use' }, 409),
    });
    const user = userEvent.setup();
    renderWithProviders(<WhatsAppPage />, { me: CLIENT_USER });
    await user.click(await actionItem(user, /Archivar/));
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Archivar' }));
    await waitFor(() => expect(notifyError).toHaveBeenCalled());
    expect((vi.mocked(notifyError).mock.calls[0][0] as Error).message).toMatch(/lo usa la campaña "Promo"/);
  });

  it('archivar: el Usuario del cliente no ve la acción', async () => {
    mockApi({
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT]),
      'GET /api/v1/whatsapp/config': () => jsonResponse(ENABLED),
      'GET /api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WhatsAppPage />, { me: { ...CLIENT_USER, client_role: 'user' } });
    await actionItem(userEvent, /Desactivar/);
    expect(screen.queryByRole('menuitem', { name: /Archivar/, hidden: true })).not.toBeInTheDocument();
  });
});
