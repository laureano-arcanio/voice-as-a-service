import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { __resetSessionStore, clearSession, readSession, saveSession } from './session';

describe('sesion del visitante', () => {
  beforeEach(() => __resetSessionStore());
  afterEach(() => vi.restoreAllMocks());

  it('guarda, lee y borra por widget', () => {
    saveSession('widget-a', 'jwt-a');
    saveSession('widget-b', 'jwt-b');
    expect(readSession('widget-a')).toBe('jwt-a');
    expect(readSession('widget-b')).toBe('jwt-b');
    clearSession('widget-a');
    expect(readSession('widget-a')).toBeNull();
    expect(readSession('widget-b')).toBe('jwt-b');
  });

  it('sigue andando con localStorage bloqueado (respaldo en memoria)', () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('storage bloqueado');
    });
    __resetSessionStore();
    saveSession('widget-a', 'jwt');
    expect(readSession('widget-a')).toBe('jwt');
    clearSession('widget-a');
    expect(readSession('widget-a')).toBeNull();
  });
});
