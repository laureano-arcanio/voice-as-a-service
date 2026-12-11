import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AgentDetail } from '@/api/types';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { TestsTab } from './TestsTab';

const AGENT = {
  id: 'ag-1', client_id: 'c-1', name: 'Recepción', slug: 'recepcion', version: 3, archived: false,
  definition: { tools: [] },
} as unknown as AgentDetail;

const RUN = {
  id: 'r1', client_id: 'c-1', agent_id: 'ag-1', status: 'done', repetitions: 5,
  variants: [{ key: 'publicada', version: 3 }],
  cases: [{ id: 'tc-1', name: 'Salidas a Castelli', checks: [{ type: 'dice', text: 'hola' }], known_failure: false }],
  done: 5, total: 5, input_tokens: 0, output_tokens: 0, error: null,
  created_at: '2026-11-20T10:00:00Z', started_at: '2026-11-20T10:00:00Z', finished_at: '2026-11-20T10:01:00Z',
  cancel_requested_at: null,
  summary: [{ case_id: 'tc-1', variants: [{ key: 'publicada', passed: 4, total: 5, fallbacks: 0, models: { 'OpenRouter · glm-5': 5 } }] }],
  results: [
    {
      case_id: 'tc-1', name: 'Salidas a Castelli', known_failure: false,
      variants: [{ key: 'publicada', version: 3, passed: 4, total: 5, errors: 0, repetitions: [
        { text: 'Respuesta de prueba', tool_calls: [], failures: [], ms: 10, input_tokens: 1, output_tokens: 1, llm: {}, tools: [], passed: true },
      ] }],
    },
  ],
};

const CASE = {
  id: 'tc-1', client_id: 'c-1', agent_id: 'ag-1', name: 'Salidas a Castelli', known_failure: false,
  created_at: '2026-11-20T09:00:00Z', last_run: null,
};

function mockApi() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const path = new URL(req.url).pathname;
      if (path === '/api/v1/agents/ag-1/test-cases') return jsonResponse([CASE]);
      if (path === '/api/v1/agents/ag-1/test-runs') return jsonResponse([{ ...RUN, results: null }]);
      if (path === '/api/v1/agents/ag-1/test-runs/r1') return jsonResponse(RUN);
      if (path === '/api/v1/agents/ag-1/test-cases/tc-1')
        return jsonResponse({ ...CASE, checks: [], tool_results: [], snapshot: { messages: [], user_message: 'hola' }, history: [], updated_at: CASE.created_at });
      return jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('TestsTab', () => {
  it('la fila de la corrida muestra el modelo y el pasa X/N, y un clic abre el detalle con casos plegables', async () => {
    mockApi();
    const { router } = renderWithProviders(<TestsTab agent={AGENT} />, { me: CLIENT_USER, path: '/agents/ag-1/evals' });
    expect(await screen.findByText('OpenRouter · glm-5')).toBeInTheDocument();
    expect(screen.getByText('pasa 4/5')).toBeInTheDocument();

    await userEvent.click(screen.getByText('OpenRouter · glm-5'));
    await waitFor(() => expect(router.state.location.search).toContain('run=r1'));
    const toggle = await screen.findByRole('button', { name: /Salidas a Castelli/ });
    expect(toggle).toHaveAttribute('aria-expanded', 'true'); // un solo caso: abierto
    await userEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await userEvent.click(toggle);
    expect(await screen.findByText('Respuesta de prueba')).toBeInTheDocument();
  });

  it('con run= en la URL abre el detalle y «Corridas» vuelve a la lista', async () => {
    mockApi();
    const { router } = renderWithProviders(<TestsTab agent={AGENT} />, { me: CLIENT_USER, path: '/agents/ag-1/evals?run=r1' });
    await screen.findByText(/Corrida del/);
    await userEvent.click(screen.getByRole('button', { name: 'Corridas' }));
    await waitFor(() => expect(router.state.location.search).not.toContain('run='));
    expect(router.state.location.pathname).toBe('/agents/ag-1/evals');
  });

  it('la vista Casos abre el detalle del caso desde la fila', async () => {
    mockApi();
    renderWithProviders(<TestsTab agent={AGENT} />, { me: CLIENT_USER, path: '/agents/ag-1/evals?vista=casos' });
    const row = (await screen.findByText('sin corridas')).closest('tr')!;
    await userEvent.click(within(row).getByText('sin corridas'));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
    expect(await screen.findByText('Guardar chequeos')).toBeInTheDocument();
  });
});
