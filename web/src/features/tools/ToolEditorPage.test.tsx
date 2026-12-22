import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { ClientTool } from '@/api/types';
import { CATALOG } from '@/components/variables/fixtures';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { MEDIA_NOTE } from './draft';
import { ToolEditorPage } from './ToolEditorPage';

afterEach(() => vi.unstubAllGlobals());

const TOOL: ClientTool = {
  id: 't-1',
  slug: 'fotos',
  type: 'http',
  definition: {
    description: 'Trae fotos.',
    http: { method: 'GET', url: 'https://api.ejemplo.com/fotos' },
    media: { items: 'fotos', url: 'archivo.url' },
  },
  revision: 1,
  secrets: [],
  llm_tool: null,
  media_note: MEDIA_NOTE,
  used_by: [],
  last_test_at: null,
  last_test_ok: null,
  last_test_detail: '',
  created_at: '2026-12-21T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

function mockApi() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const path = new URL(req.url).pathname;
      if (path === '/api/v1/clients/c-1/tools/fotos') return jsonResponse(TOOL);
      if (path === '/api/v1/clients/c-1/tools') return jsonResponse([TOOL]);
      if (path === '/api/v1/clients/c-1/secrets') return jsonResponse([]);
      if (path === '/api/v1/clients/c-1/credentials') return jsonResponse([]);
      if (path === '/api/v1/tools/status') return jsonResponse({ code_runner: true });
      if (path === '/api/v1/agents') return jsonResponse([]);
      if (path === '/api/v1/variables/catalog') return jsonResponse(CATALOG);
      if (path === '/api/v1/plan/features')
        return jsonResponse({
          client_id: 'c-1',
          tier_name: 'Sucursal',
          free: false,
          features: {
            custom_tools: { enabled: true, reason: null },
            code_tools: { enabled: true, reason: null },
          },
        });
      return jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
}

describe('ToolEditorPage: Lo que ve el agente', () => {
  it('muestra la nota de medios aparte, rotulada solo WhatsApp y chat web, fuera de la descripción', async () => {
    mockApi();
    renderWithProviders(<ToolEditorPage />, {
      me: CLIENT_USER,
      path: '/tools/fotos',
      routes: [{ path: '/tools/:slug', element: <ToolEditorPage /> }],
    });
    expect(await screen.findByText('Lo que ve el agente')).toBeInTheDocument();
    const pre = document.querySelector('pre.code')!;
    const shown = JSON.parse(pre.textContent!) as { function: { description: string } };
    expect(shown.function.description).toBe(
      'Trae fotos. Devuelve {"ok": true, "data": ...} o {"ok": false, "error": ...}.',
    );
    expect(pre.textContent).not.toContain(MEDIA_NOTE);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Solo WhatsApp y chat web');
    expect(alert).toHaveTextContent(MEDIA_NOTE);
  });
});
