import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ADMIN, CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import type { WebChatDetail, WebChatItem } from './api';
import { WebChatDetailPage } from './WebChatDetailPage';
import { WebChatsPage } from './WebChatsPage';

vi.mock('@/lib/notify', () => ({
  notifyError: vi.fn(),
  notifySuccess: vi.fn(),
  notifyInfo: vi.fn(),
}));

const BASE: WebChatItem = {
  id: 'cv-1',
  client_id: 'c-1',
  client_name: 'Acme',
  agent_id: 'a-1',
  agent_name: 'Ventas',
  site_host: 'shop.example',
  started_at: '2026-12-10T15:00:00Z',
  last_message_at: '2026-12-10T15:04:00Z',
  turns: 3,
  duration_seconds: 240,
  status: 'active',
  conversion: 'partial',
};
const CLOSED: WebChatItem = {
  ...BASE,
  id: 'cv-2',
  status: 'closed',
  conversion: 'complete',
  site_host: null,
};

const DETAIL: WebChatDetail = {
  ...BASE,
  agent_version: 2,
  page_url: 'https://shop.example/productos',
  close_reason: null,
  messages: [
    { role: 'user', text: 'Quiero un turno', at: '2026-12-10T15:00:00Z' },
    {
      role: 'assistant',
      text: '¡Hola! Te ayudo.',
      at: '2026-12-10T15:00:02Z',
      llm: [{ kind: 'converse', input: 'p', output: '¡Hola! Te ayudo.' }],
    },
  ],
  fields: [{ name: 'contact_name', label: 'Nombre', description: 'Nombre de la persona', value: 'Ana', rejected: null }],
  outcome: null,
  summary: 'Quiere un turno.',
  post_call_status: 'done',
  post_call_note: 'Registrado',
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
  search: string;
  body?: unknown;
}

/** Mock con método, query y cuerpo: para las acciones de la fila. */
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

describe('lista de Chat web', () => {
  it('muestra las conversaciones del cliente sin la columna Cliente', async () => {
    mockApi({
      '/api/v1/web-chats': () => jsonResponse({ items: [BASE, CLOSED], total: 2 }),
      '/api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WebChatsPage />, { me: CLIENT_USER });

    expect((await screen.findAllByText('Ventas')).length).toBe(2);
    expect(screen.getByText('shop.example')).toBeInTheDocument();
    expect(screen.getAllByText('En curso').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Cerrada').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Parciales').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Completos').length).toBeGreaterThan(0);
    expect(screen.getAllByText('4:00').length).toBe(2);
    expect(screen.queryByRole('columnheader', { name: 'Cliente' })).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual([
        '/chat-web/cv-1',
        '/chat-web/cv-2',
      ]),
    );
  });

  it('admin: columna Cliente y rutas del área admin', async () => {
    mockApi({
      '/api/v1/web-chats': () => jsonResponse({ items: [BASE], total: 1 }),
      '/api/v1/agents': () => jsonResponse([]),
      '/api/v1/clients': () => jsonResponse([{ id: 'c-1', name: 'Acme' }]),
    });
    renderWithProviders(<WebChatsPage />, { me: ADMIN });

    expect(await screen.findByRole('columnheader', { name: 'Cliente' })).toBeInTheDocument();
    await screen.findAllByRole('link');
    expect(screen.getAllByRole('link').map((a) => a.getAttribute('href'))).toEqual(['/admin/chat-web/cv-1']);
  });

  it('sin conversaciones: estado vacío con link a Mis agentes', async () => {
    mockApi({ '/api/v1/web-chats': () => jsonResponse({ items: [], total: 0 }), '/api/v1/agents': () => jsonResponse([]) });
    renderWithProviders(<WebChatsPage />, { me: CLIENT_USER });
    expect(await screen.findByText(/Todavía no hay conversaciones del chat web/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Mis agentes' }).getAttribute('href')).toBe('/agents');
  });

  it('el filtro de estado va a la API y a la URL', async () => {
    const urls = mockApi({
      '/api/v1/web-chats': () => jsonResponse({ items: [BASE], total: 1 }),
      '/api/v1/agents': () => jsonResponse([]),
    });
    const { router } = renderWithProviders(<WebChatsPage />, { me: CLIENT_USER });

    await screen.findByText('Ventas');
    await userEvent.click(screen.getByRole('textbox', { name: 'Estado' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Inactiva', hidden: true }));
    await waitFor(() => expect(router.state.location.search).toContain('status=idle'));
    await waitFor(() =>
      expect(
        urls
          .filter((u) => u.pathname === '/api/v1/web-chats')
          .at(-1)
          ?.searchParams.get('status'),
      ).toBe('idle'),
    );
  });
});

describe('acciones de la fila de Chat web', () => {
  const ANALYZED = { ...CLOSED, has_analysis: true };

  it('Admin del cliente: re-extrae con el menú de versiones y refresca la lista', async () => {
    const reqs = mockRequests({
      '/api/v1/web-chats': () => jsonResponse({ items: [ANALYZED], total: 1 }),
      '/api/v1/agents': () => jsonResponse([]),
      'POST /api/v1/calls/cv-2/analyze': () => jsonResponse({ pending: false }),
    });
    renderWithProviders(<WebChatsPage />, { me: CLIENT_USER });
    const listGets = () => reqs.filter((r) => r.method === 'GET' && r.path === '/api/v1/web-chats').length;
    await screen.findByText('Ventas');
    const before = listGets();

    await userEvent.click(screen.getByRole('button', { name: 'Volver a correr el análisis' }));
    expect(
      await screen.findByRole('menuitem', { name: 'La versión de esta conversación', hidden: true }),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole('menuitem', { name: 'La última versión del agente', hidden: true }));
    await userEvent.click(
      within(await screen.findByRole('dialog', { name: 'Volver a correr el análisis' })).getByRole('button', {
        name: 'Volver a correr',
      }),
    );
    await waitFor(() =>
      expect(reqs.some((r) => r.method === 'POST' && r.path === '/api/v1/calls/cv-2/analyze')).toBe(true),
    );
    expect(reqs.find((r) => r.method === 'POST')?.search).toBe('?version=latest');
    await waitFor(() => expect(listGets()).toBeGreaterThan(before));
    // Borrar es del admin de la plataforma.
    expect(screen.queryByRole('button', { name: 'Borrar chat' })).not.toBeInTheDocument();
  });

  it('admin: borra el chat de la fila con confirmación', async () => {
    const reqs = mockRequests({
      '/api/v1/web-chats': () => jsonResponse({ items: [CLOSED], total: 1 }),
      '/api/v1/agents': () => jsonResponse([]),
      '/api/v1/clients': () => jsonResponse([]),
      'POST /api/v1/calls/bulk-delete': () => jsonResponse({ deleted: 1 }),
    });
    renderWithProviders(<WebChatsPage />, { me: ADMIN });

    await userEvent.click(await screen.findByRole('button', { name: 'Borrar chat' }));
    const dialog = await screen.findByRole('dialog', { name: 'Borrar chat' });
    expect(within(dialog).getByText(/Se borra el chat con sus mensajes/)).toBeInTheDocument();
    expect(within(dialog).queryByText(/grabaciones/)).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(reqs.some((r) => r.method === 'POST' && r.path === '/api/v1/calls/bulk-delete')).toBe(true),
    );
    expect(reqs.find((r) => r.method === 'POST')?.body).toEqual({ ids: ['cv-2'] });
  });

  it('con el chat en curso, borrar queda deshabilitado y no se re-extrae', async () => {
    mockRequests({
      '/api/v1/web-chats': () => jsonResponse({ items: [{ ...BASE, has_analysis: true }], total: 1 }),
      '/api/v1/agents': () => jsonResponse([]),
      '/api/v1/clients': () => jsonResponse([]),
    });
    renderWithProviders(<WebChatsPage />, { me: ADMIN });

    expect(await screen.findByRole('button', { name: 'Borrar chat' })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Volver a correr el análisis' })).not.toBeInTheDocument();
  });

  it('un Usuario del cliente sin el rol de admin no ve las acciones', async () => {
    mockApi({
      '/api/v1/web-chats': () => jsonResponse({ items: [ANALYZED], total: 1 }),
      '/api/v1/agents': () => jsonResponse([]),
    });
    renderWithProviders(<WebChatsPage />, { me: { ...CLIENT_USER, client_role: 'user' } });

    await screen.findByText('Ventas');
    expect(screen.queryByRole('button', { name: 'Borrar chat' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Volver a correr el análisis' })).not.toBeInTheDocument();
  });
});

describe('detalle de Chat web', () => {
  it('muestra la conversación, los datos, el post-call y las trazas', async () => {
    mockApi({ '/api/v1/web-chats/cv-1': () => jsonResponse(DETAIL) });
    renderWithProviders(<WebChatDetailPage />, {
      me: CLIENT_USER,
      path: '/chat-web/cv-1',
      routes: [{ path: '/chat-web/:id', element: <WebChatDetailPage /> }],
    });

    expect(await screen.findByText('Quiero un turno')).toBeInTheDocument();
    expect(screen.getAllByText('¡Hola! Te ayudo.').length).toBeGreaterThan(0);
    expect(screen.getByText('Ana')).toBeInTheDocument();
    expect(screen.getByText(/Post-call: Registrado/)).toBeInTheDocument();
    expect(screen.getByText('Quiere un turno.')).toBeInTheDocument();
    // Como en el detalle de llamadas: los datos a la izquierda y la conversación a la derecha.
    const datos = screen.getByRole('heading', { name: 'Datos' });
    const conversacion = screen.getByRole('heading', { name: 'Conversación' });
    expect(datos.compareDocumentPosition(conversacion) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Las trazas del LLM son la vista privada del panel.
    await userEvent.click(screen.getByRole('switch', { name: 'Detalle técnico' }));
    expect(await screen.findByText(/converse/)).toBeInTheDocument();
  });

  it('Admin del cliente: re-extraer con el chat cerrado; en curso o siendo Usuario, no', async () => {
    const closed = { ...DETAIL, status: 'closed' as const, has_analysis: true, analysis_status: null };
    mockApi({ '/api/v1/web-chats/cv-1': () => jsonResponse(closed) });
    const first = renderWithProviders(<WebChatDetailPage />, {
      me: CLIENT_USER,
      path: '/chat-web/cv-1',
      routes: [{ path: '/chat-web/:id', element: <WebChatDetailPage /> }],
    });
    expect(await screen.findByRole('button', { name: 'Volver a correr el análisis' })).toBeInTheDocument();
    first.unmount();

    mockApi({ '/api/v1/web-chats/cv-1': () => jsonResponse({ ...DETAIL, has_analysis: true }) });
    const second = renderWithProviders(<WebChatDetailPage />, {
      me: CLIENT_USER,
      path: '/chat-web/cv-1',
      routes: [{ path: '/chat-web/:id', element: <WebChatDetailPage /> }],
    });
    await screen.findByText('Quiero un turno');
    expect(screen.queryByRole('button', { name: 'Volver a correr el análisis' })).not.toBeInTheDocument();
    second.unmount();

    mockApi({ '/api/v1/web-chats/cv-1': () => jsonResponse(closed) });
    renderWithProviders(<WebChatDetailPage />, {
      me: { ...CLIENT_USER, client_role: 'user' },
      path: '/chat-web/cv-1',
      routes: [{ path: '/chat-web/:id', element: <WebChatDetailPage /> }],
    });
    await screen.findByText('Quiero un turno');
    expect(screen.queryByRole('button', { name: 'Volver a correr el análisis' })).not.toBeInTheDocument();
  });
});
