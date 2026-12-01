import { describe, expect, it } from 'vitest';
import { runOverview } from './api';

type Input = Parameters<typeof runOverview>[0];

const base = {
  variants: [{ key: 'publicada', version: 1 }, { key: 'm0', version: 1, label: 'OpenRouter · glm' }],
  cases: [
    { id: 'a', name: 'A', known_failure: false },
    { id: 'b', name: 'B', known_failure: true },
  ],
} as Pick<Input, 'variants' | 'cases'>;

const summary = [
  {
    case_id: 'a',
    variants: [
      { key: 'publicada', passed: 4, total: 5, fallbacks: 1, models: { 'LLM de Atentina · qwen': 4 } },
      { key: 'm0', passed: 5, total: 5, fallbacks: 0, label: 'OpenRouter · glm', models: { 'OpenRouter · glm': 5 } },
    ],
  },
  {
    case_id: 'b',
    variants: [
      { key: 'publicada', passed: 0, total: 5, fallbacks: 0 },
      { key: 'm0', passed: 0, total: 5, fallbacks: 2 },
    ],
  },
];

describe('runOverview', () => {
  it('suma por variante sin los casos de falla conocida y junta modelos y respaldos', () => {
    const [pub, m0] = runOverview({ ...base, summary } as Input);
    expect(pub).toMatchObject({ name: 'Publicada', passed: 4, total: 5, fallbacks: 1, models: ['LLM de Atentina · qwen'] });
    // El nombre de la variante ya es su modelo: no se repite.
    expect(m0).toMatchObject({ name: 'OpenRouter · glm', passed: 5, total: 5, fallbacks: 2, models: [] });
  });

  it('sin summary (corrida vieja) no inventa el pasa X/N', () => {
    const [pub] = runOverview({ ...base, summary: null } as Input);
    expect(pub).toMatchObject({ passed: null, total: null, fallbacks: 0, models: [] });
  });

  it('sin models en el summary deja la lista vacía', () => {
    const [pub] = runOverview({
      ...base,
      summary: [{ case_id: 'a', variants: [{ key: 'publicada', passed: 1, total: 1, fallbacks: 0 }] }],
    } as Input);
    expect(pub).toMatchObject({ passed: 1, total: 1, models: [] });
  });
});
