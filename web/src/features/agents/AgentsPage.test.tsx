import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Agent, AgentTemplate } from '@/api/types';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { AgentsPage } from './AgentsPage';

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

const TEMPLATE: AgentTemplate = {
  id: 'asistente',
  agent: 'Asistente, asistente virtual',
  voice: 'sofia',
  objective: 'Atender y tomar el contacto.',
};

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

describe('AgentsPage', () => {
  it('cliente: crea un agente en su cuenta, sin elegir cliente', async () => {
    const calls = mockApi({
      'GET /api/v1/agents': () => jsonResponse([]),
      'GET /api/v1/agent-templates': () => jsonResponse([TEMPLATE]),
      'POST /api/v1/agents': () => jsonResponse({ ...AGENT, definition: {} }, 201),
    });
    renderWithProviders(<AgentsPage />, { me: CLIENT_USER });

    // Vacio: explica el proximo paso y ofrece la accion.
    expect(await screen.findByText(/No tenés agentes activos/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Crear agente' }));

    const dialog = await screen.findByRole('dialog', { name: 'Nuevo agente' });
    expect(within(dialog).queryByLabelText('Cliente')).not.toBeInTheDocument();
    expect(within(dialog).queryByText('Motor')).not.toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Recepción');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear agente' }));

    await waitFor(() => expect(calls.some((c) => c.method === 'POST')).toBe(true));
    expect(calls.find((c) => c.method === 'POST')?.body).toEqual({
      client_id: null,
      name: 'Recepción',
      slug: null,
      description: '',
      template_id: 'asistente',
    });
    // No pide la lista de clientes: no la necesita.
    expect(calls.some((c) => c.path === '/api/v1/clients')).toBe(false);
  });

  it('cliente: la lista no muestra la columna Cliente', async () => {
    mockApi({ 'GET /api/v1/agents': () => jsonResponse([AGENT]) });
    renderWithProviders(<AgentsPage />, { me: CLIENT_USER });
    expect(await screen.findByRole('link', { name: 'Recepción' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Nuevo agente' })).toBeInTheDocument();
    for (const name of ['Cliente', 'Motor'])
      expect(screen.queryByRole('columnheader', { name })).not.toBeInTheDocument();
  });

  it('el alta pide slug y no hay selector de cliente ni motor', async () => {
    mockApi({
      'GET /api/v1/agents': () => jsonResponse([AGENT]),
      'GET /api/v1/agent-templates': () => jsonResponse([TEMPLATE]),
    });
    renderWithProviders(<AgentsPage />, { me: CLIENT_USER });
    expect(await screen.findByRole('link', { name: 'Recepción' })).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Motor' })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Nuevo agente' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nuevo agente' });
    expect(within(dialog).queryByLabelText('Cliente')).not.toBeInTheDocument();
    expect(within(dialog).getByLabelText('Slug')).toBeInTheDocument();
    expect(within(dialog).queryByText('Motor')).not.toBeInTheDocument();
  });

  it('la columna Publicado en muestra los íconos de número, WhatsApp, link y chat web', async () => {
    const published = {
      phone_numbers: ['+5493511234567'],
      whatsapp_numbers: ['+5493517654321'],
      call_link_url: 'https://llamar.x/abc',
      web_chat: true,
    };
    const withAll = { ...AGENT, id: 'ag-2', name: 'Ventas', published };
    mockApi({ 'GET /api/v1/agents': () => jsonResponse([AGENT, withAll]) });
    renderWithProviders(<AgentsPage />, { me: CLIENT_USER });
    const row = (name: string) => screen.getByRole('link', { name }).closest('tr') as HTMLElement;
    await screen.findByRole('link', { name: 'Recepción' });

    expect(screen.getByRole('columnheader', { name: 'Publicado en' })).toBeInTheDocument();
    expect(within(row('Ventas')).getByLabelText(/Teléfono: /)).toBeInTheDocument();
    expect(within(row('Ventas')).getByLabelText(/WhatsApp: /)).toBeInTheDocument();
    expect(within(row('Ventas')).getByRole('link', { name: 'Link para llamar' })).toHaveAttribute(
      'href',
      'https://llamar.x/abc',
    );
    expect(within(row('Ventas')).getByLabelText('Chat web')).toBeInTheDocument();
    // Sin nada publicado, la columna queda vacía.
    expect(within(row('Recepción')).queryByLabelText(/Teléfono: /)).not.toBeInTheDocument();
    expect(within(row('Recepción')).getByText('–')).toBeInTheDocument();
  });
});
