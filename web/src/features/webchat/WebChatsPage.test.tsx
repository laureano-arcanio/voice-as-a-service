import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ADMIN, CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import type { WebChatDetail, WebChatItem } from './api';
import { WebChatDetailPage } from './WebChatDetailPage';
import { WebChatsPage } from './WebChatsPage';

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
});
