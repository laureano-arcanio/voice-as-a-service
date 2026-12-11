import { describe, expect, it } from 'vitest';
import { tabFromPath } from './tabs';

describe('tabFromPath', () => {
  it('el índice y la barra final son Prompt', () => {
    expect(tabFromPath(undefined)).toBe('prompt');
    expect(tabFromPath('')).toBe('prompt');
    expect(tabFromPath('/')).toBe('prompt');
  });

  it('cada segmento abre su pestaña', () => {
    expect(tabFromPath('datos')).toBe('datos');
    expect(tabFromPath('herramientas')).toBe('herramientas');
    expect(tabFromPath('voz')).toBe('voz');
    expect(tabFromPath('modelo')).toBe('modelo');
    expect(tabFromPath('versiones')).toBe('versiones');
    expect(tabFromPath('evals')).toBe('evals');
    expect(tabFromPath('probar')).toBe('probar');
    expect(tabFromPath('link')).toBe('link');
    expect(tabFromPath('chatweb')).toBe('chatweb');
  });

  it('normaliza barras finales y de más', () => {
    expect(tabFromPath('evals/')).toBe('evals');
    expect(tabFromPath('/voz//')).toBe('voz');
  });

  it('un segmento desconocido cae en Prompt', () => {
    expect(tabFromPath('resumen')).toBe('prompt');
    expect(tabFromPath('json')).toBe('prompt');
    expect(tabFromPath('pruebas')).toBe('prompt');
  });
});
