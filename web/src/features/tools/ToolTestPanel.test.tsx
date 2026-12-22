import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { ToolTestPanel } from './ToolTestPanel';

afterEach(() => vi.unstubAllGlobals());

describe('ToolTestPanel', () => {
  it('manda el número de ejemplo como from y como phone ({{call.phone}} no queda vacío)', async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init);
        const path = new URL(req.url).pathname;
        if (path === '/api/v1/clients/c-1/tools/test') {
          bodies.push(await req.json());
          return jsonResponse({
            ok: true,
            status: 200,
            ms: 3,
            data: {},
            error: null,
            llm: '{}',
            request: null,
            logs: [],
            assigned: {},
          });
        }
        return jsonResponse([]);
      }),
    );
    renderWithProviders(
      <ToolTestPanel
        clientId="c-1"
        type="http"
        definition={{ description: 'x', http: { method: 'POST', url: 'https://x.com/a' } }}
        secrets={[]}
      />,
      { me: CLIENT_USER },
    );
    await userEvent.type(screen.getByLabelText(/Número de quien llama/), '+5491100000000');
    await userEvent.click(screen.getByRole('button', { name: 'Probar herramienta' }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({
      call: { from: '+5491100000000', phone: '+5491100000000', channel: 'voice', mode: 'inbound' },
    });
  });

  it('manda los valores de las variables que nombra la definición', async () => {
    const bodies: unknown[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init);
        const path = new URL(req.url).pathname;
        if (path === '/api/v1/clients/c-1/tools/test') {
          bodies.push(await req.json());
          return jsonResponse({
            ok: true,
            status: 200,
            ms: 3,
            data: {},
            error: null,
            llm: '{}',
            request: null,
            logs: [],
            assigned: {},
          });
        }
        return jsonResponse([]);
      }),
    );
    renderWithProviders(
      <ToolTestPanel
        clientId="c-1"
        type="http"
        definition={{
          description: 'x',
          http: { method: 'GET', url: 'https://x.com/a', headers: { 'X-Deuda': '{{deuda}}' } },
        }}
        secrets={[]}
      />,
      { me: CLIENT_USER },
    );
    await userEvent.type(await screen.findByLabelText('{{deuda}}'), '125000');
    await userEvent.click(screen.getByRole('button', { name: 'Probar herramienta' }));
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ variables: { deuda: '125000' } });
  });

  it('lista los medios de la prueba con host, tamaño, estado y motivo', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const req = input instanceof Request ? input : new Request(input, init);
        const path = new URL(req.url).pathname;
        if (path === '/api/v1/clients/c-1/tools/test') {
          return jsonResponse({
            ok: true,
            status: 200,
            ms: 3,
            data: {},
            error: null,
            llm: '{}',
            request: null,
            logs: [],
            assigned: {},
            media: [
              {
                tipo: 'imagen',
                descripcion: 'La fachada',
                host: 'api.ejemplo.com',
                bytes: 1234,
                estado: 'se envía con tu respuesta',
              },
              {
                tipo: 'video',
                descripcion: '',
                host: 'api.ejemplo.com',
                bytes: null,
                estado: 'no se pudo obtener: HTTP 500',
              },
            ],
          });
        }
        return jsonResponse([]);
      }),
    );
    renderWithProviders(
      <ToolTestPanel
        clientId="c-1"
        type="http"
        definition={{ description: 'x', http: { method: 'GET', url: 'https://x.com/a' } }}
        secrets={[]}
      />,
      { me: CLIENT_USER },
    );
    await userEvent.click(screen.getByRole('button', { name: 'Probar herramienta' }));
    const group = await screen.findByRole('group', { name: 'Imágenes y videos' });
    expect(within(group).getByText('imagen')).toBeInTheDocument();
    expect(within(group).getByText('La fachada')).toBeInTheDocument();
    expect(within(group).getByText('1234 bytes')).toBeInTheDocument();
    expect(within(group).getByText('se envía con tu respuesta')).toBeInTheDocument();
    expect(within(group).getByText('no se pudo obtener: HTTP 500')).toBeInTheDocument();
  });
});
