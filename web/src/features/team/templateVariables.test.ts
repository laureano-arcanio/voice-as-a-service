import { describe, expect, it } from 'vitest';
import type { ClientTool } from '@/api/types';
import { templateVariables } from './templateVariables';

const tool = (slug: string, assign: string[]): ClientTool =>
  ({
    id: `id-${slug}`,
    slug,
    type: 'http',
    definition: { assign: assign.map((v) => ({ var: v, path: 'data.x' })) },
  }) as unknown as ClientTool;

const PLATFORM = ['area', 'persona', 'cliente', 'nombre', 'resumen', 'horario'];

describe('variables de una plantilla del área', () => {
  it('trae plataforma, pre-call, herramientas de la conversación y declaradas, en ese orden y con su detalle', () => {
    const out = templateVariables({
      platform: PLATFORM,
      definitions: [
        {
          id: 'ag-1',
          name: 'Ventas',
          definition: {
            workflows: { pre_call: { tool: 'nota_previa' }, post_call: { tool: 'cerrar' } },
            tools: [{ tool: 'buscar_pedido' }],
            variables: [{ name: 'deuda', description: 'Lo que debe' }],
          },
        },
      ],
      tools: [
        tool('nota_previa', ['nota']),
        tool('buscar_pedido', ['pedido', 'nota']),
        tool('cerrar', ['resultado']),
      ],
    });
    expect(out.map((v) => v.name)).toEqual([...PLATFORM, 'nota', 'pedido', 'deuda']);
    expect(out[0]).toEqual({ name: 'area', detail: 'El área a la que se deriva · siempre' });
    expect(out.find((v) => v.name === 'nombre')?.detail).toMatch(/nombre del contacto/);
    // El pre-call corre al empezar: su dato siempre llega, y gana el primero por el dedupe.
    expect(out.find((v) => v.name === 'nota')?.detail).toBe('La asigna nota_previa · siempre');
    expect(out.find((v) => v.name === 'pedido')?.detail).toBe(
      'La asigna buscar_pedido · sólo si ya corrió',
    );
    expect(out.find((v) => v.name === 'deuda')?.detail).toBe(
      'Lo que debe · declarada por el agente Ventas',
    );
  });

  it('no ofrece las del post-call ni nombres que no sirven como valor', () => {
    const out = templateVariables({
      platform: [...PLATFORM, 'raro nombre'],
      definitions: [
        {
          id: 'ag-1',
          name: 'Ventas',
          definition: {
            workflows: { post_call: { tool: 'cerrar' } },
            variables: [{ name: 'Ficha' }, { name: 'cliente', description: 'declarada' }],
          },
        },
      ],
      tools: [tool('cerrar', ['resultado', 'ok_2'])],
    });
    const names = out.map((v) => v.name);
    expect(names).not.toContain('resultado');
    expect(names).not.toContain('ok_2');
    expect(names).not.toContain('Ficha');
    expect(names).not.toContain('raro nombre');
    // Dedupe por nombre: gana la de la plataforma.
    expect(names.filter((n) => n === 'cliente')).toHaveLength(1);
    expect(out.find((v) => v.name === 'cliente')?.detail).toMatch(/teléfono/);
  });

  it('una variable de la plataforma sin texto conocido va sin detalle', () => {
    const out = templateVariables({ platform: ['otra', 'area'], definitions: [], tools: [] });
    expect(out).toEqual([
      { name: 'otra', detail: '' },
      { name: 'area', detail: 'El área a la que se deriva · siempre' },
    ]);
  });
});
