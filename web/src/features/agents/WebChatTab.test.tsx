import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Agent, WebWidget, WebWidgetState } from '@/api/types';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { WebChatTab } from './WebChatTab';

const AGENT: Agent = {
  id: 'ag-1',
  client_id: 'c-1',
  name: 'Recepción',
  slug: 'recepcion',
  description: '',
  version: 1,
  archived: false,
  voice: 'sofia',
  created_at: '2026-10-01T12:00:00Z',
  updated_at: '2026-10-01T12:00:00Z',
};

const WIDGET: WebWidget = {
  id: 'w-1',
  agent_id: 'ag-1',
  token: 'abc123def456',
  script_url: 'https://panel.test/chat/widget.js',
  snippet: '<script src="https://panel.test/chat/widget.js" data-widget="abc123def456" async></script>',
  page_url: 'https://panel.test/chat/w/abc123def456',
  test_url: 'https://panel.test/chat/prueba/abc123def456',
  image_url: null,
  title: '',
  subtitle: '',
  color: '#2456e6',
  position: 'right',
  privacy_url: '',
  paused: false,
  allowed_origins: ['shop.com.ar'],
  last_seen_host: null,
  last_seen_at: null,
  created_at: '2026-10-01T12:00:00Z',
};

const USAGE = {
  widgets: { used: 1, limit: 1 },
  conversations: { used: 0, limit: 30 },
  turns: { used: 0, limit: 150 },
  active: { used: 0, limit: 1 },
};

function state(overrides: Partial<WebWidgetState> = {}): WebWidgetState {
  return {
    widget: WIDGET,
    plan_max: 1,
    plan_used: 1,
    enabled: true,
    default_title: 'Recepción',
    usage: USAGE,
    ...overrides,
  };
}

function features(webChat = true) {
  return {
    client_id: 'c-1',
    tier_name: 'Free',
    free: true,
    features: {
      web_chat: {
        enabled: webChat,
        reason: webChat ? null : 'Disponible en el plan Mostrador.',
      },
      white_label: { enabled: false, reason: null },
    },
  };
}

function mockApi(routes: Record<string, () => Response>) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      const text = req.method === 'GET' ? '' : await req.clone().text();
      calls.push({ method: req.method, path: url.pathname, body: text ? JSON.parse(text) : null });
      const route = routes[`${req.method} ${url.pathname}`];
      return route ? route() : jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

describe('WebChatTab', () => {
  it('sin chat: explica qué es y ofrece crearlo', async () => {
    mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () =>
        jsonResponse(state({ widget: null, plan_used: 0 })),
      'GET /api/v1/plan/features': () => jsonResponse(features()),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });

    expect(await screen.findByText(/Pegá una burbuja en tu sitio/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear chat web' })).toBeEnabled();
    expect(screen.queryByText(/no incluye el chat web/)).not.toBeInTheDocument();
  });

  it('plan sin chat web: avisa y no deja crearlo', async () => {
    mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () =>
        jsonResponse(state({ widget: null, plan_max: 0, plan_used: 0 })),
      'GET /api/v1/plan/features': () => jsonResponse(features(false)),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });

    expect(await screen.findByText(/Tu plan Free no incluye el chat web/)).toBeInTheDocument();
    expect(screen.getByText(/Disponible en el plan Mostrador/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Crear chat web' })).toBeDisabled();
  });

  it('dominio inválido: lo dice al escribirlo y no manda el pedido', async () => {
    const calls = mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () => jsonResponse(state()),
      'GET /api/v1/plan/features': () => jsonResponse(features()),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });
    await screen.findByText('Dónde aparece');

    const input = screen.getByPlaceholderText('mitienda.com.ar');
    await userEvent.type(input, '1.2.3.4{Enter}');
    expect(await screen.findByText(/Dominio 2: «1\.2\.3\.4» no es un dominio válido/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText(/Dominio 2: «1\.2\.3\.4» no es un dominio válido/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  it('marca el error de sintaxis mientras se escribe el dominio', async () => {
    mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () => jsonResponse(state()),
      'GET /api/v1/plan/features': () => jsonResponse(features()),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });
    await screen.findByText('Dónde aparece');

    await userEvent.type(
      screen.getByPlaceholderText('mitienda.com.ar'),
      'https://{Enter}',
    );
    expect(
      await screen.findByText(/Dominio 2: «https:\/\/» no es un dominio válido/),
    ).toBeInTheDocument();
  });

  it('los 422 por dominio se muestran con su posición', async () => {
    mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () => jsonResponse(state()),
      'GET /api/v1/plan/features': () => jsonResponse(features()),
      'PATCH /api/v1/agents/ag-1/web-widget': () =>
        jsonResponse(
          {
            detail: 'Dominio no válido',
            code: 'invalid_origin',
            errors: [{ path: 'allowed_origins.0', message: 'No es un dominio válido' }],
          },
          422,
        ),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });
    await screen.findByText('Dónde aparece');

    await userEvent.type(screen.getByLabelText('Título'), '!');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    expect(await screen.findByText(/Dominio 1: No es un dominio válido/)).toBeInTheDocument();
  });


  it('guarda sin el switch "Ocultar con Atentina" ni hide_branding', async () => {
    const calls = mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () => jsonResponse(state()),
      'GET /api/v1/plan/features': () => jsonResponse(features()),
      'PATCH /api/v1/agents/ag-1/web-widget': () => jsonResponse(WIDGET),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });
    await screen.findByText('Dónde aparece');

    expect(screen.queryByText('Ocultar con Atentina')).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Bienvenida')).not.toBeInTheDocument();
    expect(screen.getByText(/Al abrirse, el chat muestra el primer mensaje del agente/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Conversación/ })).toHaveAttribute(
      'href',
      '/agents/ag-1?tab=conversacion',
    );
    await userEvent.type(screen.getByLabelText('Título'), '!');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));

    await waitFor(() => expect(calls.some((c) => c.method === 'PATCH')).toBe(true));
    const patch = calls.find((c) => c.method === 'PATCH');
    expect(patch?.body).not.toHaveProperty('hide_branding');
    expect(patch?.body).not.toHaveProperty('welcome_text');
  });

  it('muestra el uso del mes y cuándo se vio por última vez', async () => {
    mockApi({
      'GET /api/v1/agents/ag-1/web-widget': () =>
        jsonResponse(
          state({
            widget: { ...WIDGET, last_seen_host: 'shop.com.ar', last_seen_at: '2026-12-10T10:00:00Z' },
            usage: {
              widgets: { used: 1, limit: 1 },
              conversations: { used: 312, limit: 300 },
              turns: { used: 2140, limit: 3000 },
              active: { used: 2, limit: 2 },
            },
          }),
        ),
      'GET /api/v1/plan/features': () => jsonResponse(features()),
    });
    renderWithProviders(<WebChatTab agent={AGENT} />, { me: CLIENT_USER });

    expect(await screen.findByText(/312 de 300 conversaciones/)).toBeInTheDocument();
    expect(screen.getByText(/2\.140 de 3\.000 turnos este mes/)).toBeInTheDocument();
    expect(screen.getByText(/2 a la vez/)).toBeInTheDocument();
    expect(screen.getByText(/Visto por última vez en shop\.com\.ar/)).toBeInTheDocument();
    // El código con copiar y la vista previa del iframe.
    expect(screen.getByLabelText('Copiar código')).toBeInTheDocument();
    expect(screen.getByTitle('Vista previa del chat web')).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole('button', { name: 'Pausar' })).toBeInTheDocument());
    const card = screen.getByText('Dónde aparece').closest('div');
    expect(card).toBeTruthy();
    expect(within(card as HTMLElement).getAllByText(/script/).length).toBeGreaterThan(0);
  });
});
