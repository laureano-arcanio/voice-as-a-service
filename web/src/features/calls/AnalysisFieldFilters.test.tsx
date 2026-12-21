import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { ReactElement } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { MessagesPage } from '@/features/messages/MessagesPage';
import { WebChatsPage } from '@/features/webchat/WebChatsPage';
import { ConversationsPage } from './ConversationsPage';

vi.mock('@/lib/notify', () => ({ notifyError: vi.fn(), notifySuccess: vi.fn(), notifyInfo: vi.fn() }));

const AGENT = { id: 'ag-1', name: 'Ventas', archived: false };
const AGENT_2 = { id: 'ag-2', name: 'Soporte', archived: false };
const FIELDS = [
  { name: 'cantidad', label: 'Cantidad', type: 'integer', options: [], current: true },
  { name: 'tipo', label: 'Clase', type: 'choice', options: ['a', 'b'], current: true },
  { name: 'vip', label: 'VIP', type: 'boolean', options: [], current: true },
  { name: 'nota', label: 'Nota', type: 'string', options: [], current: false },
];

/** El filtro es el mismo componente en las tres listas: cada una lo cablea con su hook y su pedido. */
const PAGES: [string, string, ReactElement][] = [
  ['Conversaciones', '/api/v1/calls', <ConversationsPage />],
  ['Mensajes', '/api/v1/messages', <MessagesPage />],
  ['Chat web', '/api/v1/web-chats', <WebChatsPage />],
];

function mockApi(list: string) {
  const urls: URL[] = [];
  const routes: Record<string, unknown> = {
    [list]: { items: [], total: 0 },
    '/api/v1/agents': [AGENT, AGENT_2],
    '/api/v1/agents/ag-1/analysis-fields': FIELDS,
    '/api/v1/agents/ag-2/analysis-fields': [],
  };
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL((input instanceof Request ? input : new Request(input)).url);
      urls.push(url);
      return jsonResponse(routes[url.pathname] ?? []);
    }),
  );
  return (name: string) => urls.filter((u) => u.pathname === list).at(-1)?.searchParams.getAll(name);
}

afterEach(() => vi.unstubAllGlobals());

describe.each(PAGES)('filtro por datos del análisis: %s', (_name, list, page) => {
  it('se arma con el agente, va a la URL y a la API, y cambiar de agente lo borra', async () => {
    const sent = mockApi(list);
    const { router } = renderWithProviders(page, { me: CLIENT_USER, path: '/?agent=ag-1' });

    await userEvent.click(await screen.findByRole('button', { name: 'Agregar dato' }));
    await userEvent.click(screen.getByRole('textbox', { name: 'Dato' }));
    // El dato de una versión anterior va en su grupo.
    expect(await screen.findByText('Versiones anteriores')).toBeInTheDocument();
    await userEvent.click(await screen.findByRole('option', { name: 'Cantidad', hidden: true }));
    await userEvent.click(screen.getByRole('textbox', { name: 'Operador' }));
    // Un entero ofrece comparar (no `contiene`).
    expect(await screen.findByRole('option', { name: 'hasta', hidden: true })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'contiene', hidden: true })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: 'desde', hidden: true }));
    await userEvent.type(screen.getByRole('textbox', { name: 'Valor' }), '3');
    await waitFor(() => expect(router.state.location.search).toContain('f=cantidad%3Agte%3A3'));
    await waitFor(() => expect(sent('field')).toEqual(['cantidad:gte:3']));
    expect(sent('agent_id')).toEqual(['ag-1']);

    // Un choice ofrece sus opciones.
    await userEvent.click(screen.getByRole('button', { name: 'Agregar dato' }));
    await userEvent.click(screen.getAllByRole('textbox', { name: 'Dato' })[1]);
    await userEvent.click((await screen.findAllByRole('option', { name: 'Clase', hidden: true })).at(-1)!);
    await userEvent.click(screen.getAllByRole('textbox', { name: 'Operador' })[1]);
    await userEvent.click((await screen.findAllByRole('option', { name: 'es', hidden: true })).at(-1)!);
    await userEvent.click(screen.getAllByRole('textbox', { name: 'Valor' })[1]);
    expect(await screen.findByRole('option', { name: 'a', hidden: true })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('option', { name: 'b', hidden: true }));
    await waitFor(() => expect(sent('field')).toEqual(['cantidad:gte:3', 'tipo:eq:b']));

    // Cambiar de agente borra los datos de la URL y de la API.
    await userEvent.click(screen.getByRole('textbox', { name: 'Agente' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Soporte', hidden: true }));
    await waitFor(() => expect(router.state.location.search).not.toContain('f='));
    await waitFor(() => expect(sent('field')).toEqual([]));
  });

  it('lee los datos de la URL; sin agente no los manda', async () => {
    const sent = mockApi(list);
    renderWithProviders(page, { me: CLIENT_USER, path: '/?agent=ag-1&f=vip:eq:true&f=tipo:empty' });
    await waitFor(() => expect(sent('field')).toEqual(['vip:eq:true', 'tipo:empty']));
    expect(await screen.findAllByRole('textbox', { name: 'Dato' })).toHaveLength(2);
  });

  it('sin agente elegido no hay filtro de datos ni se manda field', async () => {
    const sent = mockApi(list);
    renderWithProviders(page, { me: CLIENT_USER, path: '/?f=vip:eq:true' });
    await waitFor(() => expect(sent('agent_id')).toBeDefined());
    expect(sent('field')).toEqual([]);
    expect(screen.queryByRole('button', { name: 'Agregar dato' })).not.toBeInTheDocument();
  });
});
