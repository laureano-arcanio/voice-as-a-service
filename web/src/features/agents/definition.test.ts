import { describe, expect, it } from 'vitest';
import { readWorkflow, toJsonText } from './definition';

const def = {
  id: 'demo',
  version: 3,
  agent: { name: 'Sofía', language: 'es-AR', voice: 'sofia' },
  prompt: '# Identidad\nSos Sofía.\n\n# Objetivo\nAgendar una demo.\n',
  first_message: 'Hola',
  first_message_delay_ms: 300,
  variables: [
    { name: 'deuda', default: '1000', description: 'Lo que debe' },
    { name: 'saludo', default: '', description: '' },
  ],
  analysis: {
    summary: false,
    instructions: 'Extraé lo que dijo.',
    fields: [
      { name: 'z', description: 'Zeta', type: 'string' },
      { name: 'a', label: 'Alfa', description: 'Alfa', type: 'choice', options: ['si', 'no'] },
      { name: 'm', description: 'Me', type: 'boolean' },
    ],
  },
};

describe('readWorkflow', () => {
  it('lee prompt, variables y el análisis en el orden de las listas', () => {
    const w = readWorkflow(def);
    expect(w.prompt).toContain('# Objetivo');
    expect(w.firstMessage).toBe('Hola');
    expect(w.firstMessageDelayMs).toBe(300);
    expect(w.variables.map((v) => [v.name, v.default])).toEqual([
      ['deuda', '1000'],
      ['saludo', ''],
    ]);
    expect(w.fields.map((f) => f.name)).toEqual(['z', 'a', 'm']);
    expect(w.fields[1]).toMatchObject({ label: 'Alfa', type: 'choice', options: ['si', 'no'] });
    expect(w.analysisInstructions).toBe('Extraé lo que dijo.');
    expect(w.analysisPrompt).toBe('');
    expect(w.summary).toBe(false);
    expect(w.agent.voice).toBe('sofia');
  });

  it('lee el prompt del análisis (nuevo) y las instrucciones viejas a la vez', () => {
    const w = readWorkflow({
      ...def,
      analysis: { ...def.analysis, prompt: 'Sos el extractor de esta cuenta.' },
    });
    expect(w.analysisPrompt).toBe('Sos el extractor de esta cuenta.');
    expect(w.analysisInstructions).toBe('Extraé lo que dijo.');
  });

  it('lee el bloque knowledge; sin el bloque queda null', () => {
    const knowledge = {
      bases: ['precios', 'horarios'],
      when: 'Cuando pregunten.',
      media_when: 'Cuando pidan fotos.',
      max_results: 4,
      gaps: { enabled: true, base: 'horarios', instructions: 'Anotá los huecos.' },
    };
    expect(readWorkflow({ ...def, knowledge }).knowledge).toEqual({
      bases: ['precios', 'horarios'],
      when: 'Cuando pregunten.',
      mediaWhen: 'Cuando pidan fotos.',
      maxResults: 4,
      gaps: { enabled: true, base: 'horarios', instructions: 'Anotá los huecos.' },
    });
    expect(readWorkflow({ ...def, knowledge: { bases: ['precios'] } }).knowledge).toEqual({
      bases: ['precios'],
      when: '',
      mediaWhen: '',
      maxResults: 3,
      gaps: { enabled: false, base: null, instructions: '' },
    });
    expect(readWorkflow(def).knowledge).toBeNull();
  });

  it('tolera definiciones incompletas', () => {
    const w = readWorkflow({});
    expect(w.fields).toEqual([]);
    expect(w.variables).toEqual([]);
    expect(w.summary).toBe(true);
    expect(w.external).toBe(false);
  });

});

describe('toJsonText', () => {
  it('indenta la definición', () => {
    expect(toJsonText({ a: 1 })).toBe('{\n  "a": 1\n}');
  });
});
