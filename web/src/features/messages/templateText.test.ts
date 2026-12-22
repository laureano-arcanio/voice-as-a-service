import { describe, expect, it } from 'vitest';
import { findTemplate, renderTemplate } from './templateText';

const COMPONENTS = [
  { type: 'HEADER', format: 'TEXT', text: 'Consulta nueva' },
  { type: 'BODY', text: 'Hola, {{1}} pide: {{2}}.' },
  { type: 'FOOTER', text: 'Atentina' },
  { type: 'BUTTONS', buttons: [] },
];

describe('renderTemplate', () => {
  it('arma encabezado, cuerpo con los valores y pie', () => {
    expect(renderTemplate(COMPONENTS, [{ value: 'Laura' }, { name: 'resumen', value: 'un turno' }])).toBe(
      'Consulta nueva\n\nHola, Laura pide: un turno.\n\nAtentina',
    );
  });
  it('sin valores deja los {{n}} a la vista', () => {
    expect(renderTemplate(COMPONENTS, [])).toContain('Hola, {{1}} pide: {{2}}.');
    expect(renderTemplate(COMPONENTS, [{ value: 'Laura' }])).toContain('Laura pide: {{2}}.');
  });
});

describe('findTemplate', () => {
  const list = [
    { name: 'a', language: 'es' },
    { name: 'a', language: 'en' },
  ];
  it('por nombre e idioma; sin idioma, la primera', () => {
    expect(findTemplate(list, 'a', 'en')).toBe(list[1]);
    expect(findTemplate(list, 'a', null)).toBe(list[0]);
  });
  it('no encontrada', () => {
    expect(findTemplate(list, 'b', null)).toBeUndefined();
    expect(findTemplate(list, 'a', 'pt')).toBeUndefined();
    expect(findTemplate(undefined, 'a')).toBeUndefined();
  });
});
