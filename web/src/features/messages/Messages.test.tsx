import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ADMIN, CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import type { MessageDetail, MessageItem } from './api';
import { errorText } from './labels';
import { MessageDetailPage } from './MessageDetailPage';
import { MessagesPage } from './MessagesPage';

const BASE: MessageItem = {
  id: 'm-1',
  kind: 'message',
  direction: 'out',
  type: 'team_notice',
  purpose: 'aviso',
  created_at: '2026-11-30T15:00:00Z',
  client_id: 'c-1',
  client_name: 'Acme',
  wa_id: '5493515550001',
  name: 'Ana Pérez',
  business_number: '+5493510000001',
  status: 'delivered',
  error: null,
  conversation_id: 'cv-9',
  agent_name: null,
  area_name: 'Ventas',
  template_name: 'aviso_derivacion',
  has_analysis: false,
  analysis_status: null,
  agent_version: null,
};
const CHAT: MessageItem = {
  ...BASE,
  id: 'cv-1',
  kind: 'chat',
  direction: 'in',
  type: 'chat',
  purpose: null,
  name: 'Laura Gómez',
  status: 'active',
  area_name: null,
  template_name: null,
};
const FAILED: MessageItem = {
  ...BASE,
  id: 'm-2',
  type: 'template',
  purpose: 'campana',
  status: 'not_sent',
  error: { reason: 'account_missing' },
};

function mockApi(routes: Record<string, () => Response>) {
  const urls: URL[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      urls.push(url);
      const route = routes[url.pathname];
      return route ? route() : jsonResponse([]);
    }),
  );
  return urls;
}

interface RequestLog {
  method: string;
  path: string;
  search?: string;
  body?: unknown;
}

function mockRequests(routes: Record<string, () => Response>) {
  const reqs: RequestLog[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      const body = req.method === 'POST' ? await req.clone().json().catch(() => undefined) : undefined;
      reqs.push({ method: req.method, path: url.pathname, search: url.search, body });
      const route = routes[`${req.method} ${url.pathname}`] ?? routes[url.pathname];
      return route ? route() : jsonResponse([]);
    }),
  );
  return reqs;
}

afterEach(() => vi.unstubAllGlobals());

describe('lista de Mensajes', () => {
  it('etiqueta el envío por API', async () => {
    const API: MessageItem = { ...BASE, id: 'm-3', type: 'template', purpose: 'api' };
    const OPTOUT: MessageItem = {
      ...BASE, id: 'm-4', type: 'template', purpose: 'api', status: 'not_sent', error: { reason: 'optout' },
    };
    mockApi({ '/api/v1/messages': () => jsonResponse({ items: [API, OPTOUT], total: 2 }) });
    renderWithProviders(<MessagesPage />, { me: CLIENT_USER });
    expect(await screen.findAllByText('Envío por API')).toHaveLength(2);
    expect(errorText({ reason: 'optout' }, () => '')).toBe('El contacto pidió la baja de WhatsApp');
  });

  it('mezcla chats y salientes: ícono por dirección, etiqueta y link de cada tipo', async () => {
    mockApi({ '/api/v1/messages': () => jsonResponse({ items: [CHAT, BASE, FAILED], total: 3 }) });
    renderWithProviders(<MessagesPage />, { me: CLIENT_USER });

    expect(await screen.findByLabelText('Entrante')).toBeInTheDocument();
    expect(screen.getAllByLabelText('Saliente')).toHaveLength(2);
    const table = within(screen.getByRole('table'));
    expect(table.getAllByText('+5493515550001').length).toBeGreaterThan(0);
    expect(table.getByText('Aviso de derivación')).toBeInTheDocument();
    expect(table.getByText('Campaña')).toBeInTheDocument();
    expect(table.getByText('Activa')).toBeInTheDocument();
    expect(table.getByText('Entregado')).toBeInTheDocument();
    expect(table.getByText('No enviado')).toBeInTheDocument();
    const links = screen.getAllByRole('link').map((a) => a.getAttribute('href'));
    expect(links).toEqual(['/calls/cv-1?from=mensajes', '/mensajes/m-1', '/mensajes/m-2']);
    // Cliente: sin columna Cliente ni selector de cliente.
    expect(screen.queryByRole('columnheader', { name: 'Cliente' })).not.toBeInTheDocument();
  });

  it('admin: columna Cliente y rutas del área admin', async () => {
    mockApi({ '/api/v1/messages': () => jsonResponse({ items: [CHAT, BASE], total: 2 }) });
    renderWithProviders(<MessagesPage />, { me: ADMIN });

    expect(await screen.findByRole('columnheader', { name: 'Cliente' })).toBeInTheDocument();
    await screen.findAllByRole('link');
    expect(screen.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
      '/admin/calls/cv-1?from=mensajes',
      '/admin/mensajes/m-1',
    ]);
  });

  it('los filtros van a la API y a la URL', async () => {
    const urls = mockApi({ '/api/v1/messages': () => jsonResponse({ items: [BASE], total: 1 }) });
    const { router } = renderWithProviders(<MessagesPage />, { me: CLIENT_USER, path: '/?direction=out' });

    await screen.findByText('Aviso de derivación');
    await waitFor(() =>
      expect(
        urls
          .filter((u) => u.pathname === '/api/v1/messages')
          .at(-1)
          ?.searchParams.get('direction'),
      ).toBe('out'),
    );
    await userEvent.click(screen.getByRole('textbox', { name: 'Estado' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Falló', hidden: true }));
    await waitFor(() => expect(router.state.location.search).toContain('status=failed'));
    expect(router.state.location.search).toContain('direction=out');
    await waitFor(() =>
      expect(
        urls
          .filter((u) => u.pathname === '/api/v1/messages')
          .at(-1)
          ?.searchParams.get('status'),
      ).toBe('failed'),
    );
  });

  it('sin mensajes lleva a Canales › WhatsApp', async () => {
    mockApi({ '/api/v1/messages': () => jsonResponse({ items: [], total: 0 }) });
    renderWithProviders(<MessagesPage />, { me: CLIENT_USER });
    expect(await screen.findByText(/Canales › WhatsApp/)).toBeInTheDocument();
  });

  it('admin: borra solo los chats, no los mensajes enviados', async () => {
    const reqs = mockRequests({
      '/api/v1/messages': () => jsonResponse({ items: [{ ...CHAT, status: 'closed' }, BASE], total: 2 }),
      '/api/v1/clients': () => jsonResponse([]),
      'POST /api/v1/calls/bulk-delete': () => jsonResponse({ deleted: 1 }),
    });
    renderWithProviders(<MessagesPage />, { me: ADMIN });

    await screen.findByText('Aviso de derivación');
    // Un solo botón: el de la fila del chat; el saliente no se borra como conversación.
    expect(screen.getAllByRole('button', { name: 'Borrar chat' })).toHaveLength(1);
    await userEvent.click(screen.getByRole('button', { name: 'Borrar chat' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar chat' });
    expect(within(dialog).getByText(/Se borra el chat con sus mensajes/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(reqs.some((r) => r.method === 'POST' && r.path === '/api/v1/calls/bulk-delete')).toBe(true),
    );
    expect(reqs.find((r) => r.method === 'POST')?.body).toEqual({ ids: ['cv-1'] });
  });

  it('Admin del cliente: re-extrae un chat cerrado con el menú de versiones y refresca la lista', async () => {
    const closed = { ...CHAT, status: 'closed' as const, has_analysis: true, agent_version: 2 };
    const reqs = mockRequests({
      '/api/v1/messages': () => jsonResponse({ items: [closed], total: 1 }),
      'POST /api/v1/calls/cv-1/analyze': () => jsonResponse({ pending: false }),
    });
    renderWithProviders(<MessagesPage />, { me: CLIENT_USER });
    const listGets = () => reqs.filter((r) => r.method === 'GET' && r.path === '/api/v1/messages').length;
    await screen.findByText('Laura Gómez');
    const before = listGets();

    await userEvent.click(screen.getByRole('button', { name: 'Volver a correr el análisis' }));
    fireEvent.click(await screen.findByRole('menuitem', { name: 'La última versión del agente', hidden: true }));
    await userEvent.click(
      within(await screen.findByRole('dialog', { name: 'Volver a correr el análisis' })).getByRole('button', {
        name: 'Volver a correr',
      }),
    );
    await waitFor(() =>
      expect(reqs.some((r) => r.method === 'POST' && r.path === '/api/v1/calls/cv-1/analyze')).toBe(true),
    );
    expect(reqs.find((r) => r.method === 'POST')?.search).toBe('?version=latest');
    await waitFor(() => expect(listGets()).toBeGreaterThan(before));
    expect(screen.queryByRole('button', { name: 'Borrar chat' })).not.toBeInTheDocument();
  });

  it('no ofrece re-extraer en un chat activo, sin análisis, en cola ni en un saliente', async () => {
    mockApi({
      '/api/v1/messages': () =>
        jsonResponse({
          items: [
            { ...CHAT, id: 'a', has_analysis: true },
            { ...CHAT, id: 'b', status: 'closed', has_analysis: false },
            { ...CHAT, id: 'c', status: 'closed', has_analysis: true, analysis_status: 'running' },
            { ...BASE, has_analysis: true },
          ],
          total: 4,
        }),
    });
    renderWithProviders(<MessagesPage />, { me: CLIENT_USER });
    await screen.findAllByText('Laura Gómez');
    expect(screen.queryByRole('button', { name: 'Volver a correr el análisis' })).not.toBeInTheDocument();
  });

  it('un Usuario del cliente no ve re-extraer', async () => {
    mockApi({
      '/api/v1/messages': () =>
        jsonResponse({ items: [{ ...CHAT, status: 'closed', has_analysis: true }], total: 1 }),
    });
    renderWithProviders(<MessagesPage />, { me: { ...CLIENT_USER, client_role: 'user' } });
    await screen.findByText('Laura Gómez');
    expect(screen.queryByRole('button', { name: 'Volver a correr el análisis' })).not.toBeInTheDocument();
  });

  it('con el chat activo, borrar queda deshabilitado; un Usuario no lo ve', async () => {
    mockApi({ '/api/v1/messages': () => jsonResponse({ items: [CHAT], total: 1 }) });
    const first = renderWithProviders(<MessagesPage />, { me: ADMIN });
    expect(await screen.findByRole('button', { name: 'Borrar chat' })).toBeDisabled();
    first.unmount();

    mockApi({ '/api/v1/messages': () => jsonResponse({ items: [{ ...CHAT, status: 'closed' }], total: 1 }) });
    renderWithProviders(<MessagesPage />, { me: { ...CLIENT_USER, client_role: 'user' } });
    await screen.findByText('Laura Gómez');
    expect(screen.queryByRole('button', { name: 'Borrar chat' })).not.toBeInTheDocument();
  });
});

const DETAIL: MessageDetail = {
  ...BASE,
  detail: {
    purpose: 'aviso',
    template: {
      name: 'aviso_derivacion',
      language: 'es_AR',
      params: [
        { name: 'cliente', value: 'Laura' },
        { name: 'resumen', value: 'Quiere un turno' },
      ],
    },
  },
  updated_at: null,
  origin_kind: 'chat',
  campaign: null,
  reply_conversation_id: null,
};

const ACCOUNT = { id: 'wa-1', display_phone_number: '+54 9 351 000-0001' };
const TPL = {
  id: 't1',
  name: 'aviso_derivacion',
  language: 'es_AR',
  components: [{ type: 'BODY', text: 'Hola, {{1}} escribió: {{2}}' }],
};

function renderDetail(
  d: MessageDetail,
  me = CLIENT_USER,
  templates: () => Response = () => jsonResponse([TPL]),
) {
  mockApi({
    '/api/v1/messages/m-1': () => jsonResponse(d),
    '/api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT]),
    '/api/v1/whatsapp/accounts/wa-1/templates': templates,
  });
  return renderWithProviders(<div />, {
    me,
    path: '/mensajes/m-1',
    routes: [{ path: '/mensajes/:id', element: <MessageDetailPage /> }],
  });
}

describe('detalle de un mensaje', () => {
  it('plantilla: valores por nombre, área, estado y link al chat de origen', async () => {
    renderDetail(DETAIL);

    expect(
      await screen.findByText('Plantilla aviso_derivacion (es_AR)', { exact: false }),
    ).toBeInTheDocument();
    expect(screen.getByText(/cliente: Laura/)).toBeInTheDocument();
    expect(screen.getByText(/resumen: Quiere un turno/)).toBeInTheDocument();
    expect(screen.getByText('Ventas')).toBeInTheDocument();
    expect(screen.getAllByText('Entregado').length).toBeGreaterThan(0);
    expect(screen.getByRole('link', { name: 'Ver conversación de origen' })).toHaveAttribute(
      'href',
      '/calls/cv-9?from=mensajes',
    );
    expect(screen.getByRole('link', { name: /Mensajes/ })).toHaveAttribute('href', '/mensajes');
  });

  it('con la plantilla de Meta la burbuja lleva el texto que llegó, con el aviso y los valores', async () => {
    renderDetail(DETAIL);
    expect(await screen.findByText('Hola, Laura escribió: Quiere un turno')).toBeInTheDocument();
    expect(screen.getByText(/Texto actual de la plantilla en Meta/)).toBeInTheDocument();
    expect(screen.getByText(/Plantilla aviso_derivacion \(es_AR\)/)).toBeInTheDocument();
  });

  it('si el endpoint de plantillas falla, se ve lo guardado y sin error', async () => {
    renderDetail(DETAIL, CLIENT_USER, () => jsonResponse({ detail: 'sin Meta' }, 502));
    expect(await screen.findByText(/cliente: Laura/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByText(/Texto actual de la plantilla/)).not.toBeInTheDocument());
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('not_sent: el motivo en español y sin burbuja vacía', async () => {
    renderDetail({
      ...DETAIL,
      status: 'not_sent',
      error: { reason: 'account_missing' },
      detail: {},
      conversation_id: null,
      wa_id: '',
      name: null,
    });

    const grid = (await screen.findByText('Error')).closest('div')!.parentElement!;
    expect(within(grid).getByText('No hay un número de WhatsApp para enviar')).toBeInTheDocument();
    expect(screen.getAllByText('No enviado').length).toBeGreaterThan(0);
    expect(screen.queryByText('Todavía no hay mensajes.')).not.toBeInTheDocument();
    expect(screen.queryByRole('link', { name: 'Ver conversación de origen' })).not.toBeInTheDocument();
  });

  it('rechazado por Meta: código y mensaje', async () => {
    renderDetail({ ...DETAIL, status: 'failed', error: { code: 132000, message: 'Parámetros distintos' } });
    expect(await screen.findByText('132000: Parámetros distintos')).toBeInTheDocument();
  });
});
