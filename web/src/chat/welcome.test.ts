import { describe, expect, it } from 'vitest';
import type { ThreadMessageLike } from '@assistant-ui/react';
import { replaceOpening, welcomeMessages } from './welcome';

function texts(messages: ThreadMessageLike[]): string[] {
  return messages.map((message) =>
    typeof message.content === 'string'
      ? message.content
      : message.content.map((part) => (part.type === 'text' ? part.text : '')).join(''),
  );
}

describe('bienvenida del chat', () => {
  it('sale del opening, recortada', () => {
    expect(texts(welcomeMessages('  Hola  '))).toEqual(['Hola']);
    expect(welcomeMessages('   ')).toEqual([]);
    expect(welcomeMessages(undefined)).toEqual([]);
  });

  it('la apertura de la sesion reemplaza a la de la pagina', () => {
    expect(texts(replaceOpening(welcomeMessages('Vieja'), 'Nueva'))).toEqual(['Nueva']);
  });

  it('con apertura vacia se quita y se conserva el resto', () => {
    const messages: ThreadMessageLike[] = [
      { id: 'welcome', role: 'assistant', content: [{ type: 'text', text: 'Vieja' }] },
      { id: 'user-1', role: 'user', content: [{ type: 'text', text: 'Hola' }] },
    ];
    expect(texts(replaceOpening(messages, ''))).toEqual(['Hola']);
  });

  it('sin el campo (backend viejo) no se toca nada', () => {
    const original = welcomeMessages('Vieja');
    expect(replaceOpening(original, undefined)).toBe(original);
  });

  it('si no habia bienvenida y llega texto, va primero', () => {
    const messages: ThreadMessageLike[] = [{ id: 'user-1', role: 'user', content: [{ type: 'text', text: 'Hola' }] }];
    expect(texts(replaceOpening(messages, 'Apertura'))).toEqual(['Apertura', 'Hola']);
  });
});
