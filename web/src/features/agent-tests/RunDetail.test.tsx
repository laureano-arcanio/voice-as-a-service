import { screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { RunDetail } from './RunDetail';

const v = (key: string, passed: number, extra = {}) => ({ key, version: 1, passed, total: 5, errors: 0, repetitions: [], ...extra });
const RUN = {
  id: 'r1', client_id: 'c-1', agent_id: 'ag-1', status: 'done', repetitions: 5,
  variants: [{ key: 'publicada', version: 1 }, { key: 'm0', version: 1, label: 'OpenRouter · glm' }],
  cases: [{ id: 'a', name: 'A', checks: [], known_failure: false }, { id: 'b', name: 'B', checks: [], known_failure: true }],
  done: 20, total: 20, input_tokens: 0, output_tokens: 0, error: null,
  created_at: '2026-11-20T10:00:00Z', started_at: null, finished_at: null, cancel_requested_at: null,
  summary: [],
  results: [
    { case_id: 'a', name: 'A', known_failure: false, variants: [v('publicada', 5), v('m0', 2, { label: 'OpenRouter · glm', fallbacks: 1 })] },
    { case_id: 'b', name: 'B', known_failure: true, variants: [v('publicada', 0), v('m0', 0)] },
  ],
};

afterEach(() => vi.unstubAllGlobals());

describe('RunDetail', () => {
  it('marca «empeora», la falla conocida y el respaldo en el título de cada caso', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse(RUN)));
    renderWithProviders(<RunDetail agentId="ag-1" runId="r1" onBack={() => {}} />, { me: CLIENT_USER });
    expect(await screen.findByText('empeora')).toBeInTheDocument();
    expect(screen.getAllByText('Falla conocida')).toHaveLength(1);
    expect(screen.getAllByText('1 respaldo').length).toBeGreaterThan(0);
  });
});
