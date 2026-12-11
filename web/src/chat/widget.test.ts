// Loader del chat web (web/public/widget.js) en jsdom: no se carga dos veces, ignora mensajes de otro
// origen y nunca postea con '*'. El loader es JS plano: se evalua como lo haria el navegador.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import CODE from '../../public/widget.js?raw';
const SRC = 'https://chat.example.com/widget.js';
const ORIGIN = 'https://chat.example.com';

declare global {
  interface Window {
    __atentinaChat?: boolean;
  }
}

function load(scriptSrc = SRC): void {
  const script = document.createElement('script');
  script.src = scriptSrc;
  script.setAttribute('data-widget', 'tokentoken12');
  Object.defineProperty(document, 'currentScript', { value: script, configurable: true });
  new Function(CODE)();
}

function iframe(): HTMLIFrameElement {
  const el = document.querySelector('iframe');
  expect(el).not.toBeNull();
  return el as HTMLIFrameElement;
}

function ready(data: Record<string, unknown>): void {
  window.dispatchEvent(
    new MessageEvent('message', {
      origin: ORIGIN,
      source: iframe().contentWindow as unknown as MessageEventSource,
      data: { source: 'atentina-chat', v: 1, type: 'ready', color: '#123456', position: 'left', title: 'Hola', ...data },
    }),
  );
}

beforeEach(() => {
  document.body.innerHTML = '';
  delete window.__atentinaChat;
  Reflect.deleteProperty(document, 'currentScript');
  vi.restoreAllMocks();
});

afterEach(() => {
  document.body.innerHTML = '';
  delete window.__atentinaChat;
  Reflect.deleteProperty(document, 'currentScript');
  vi.restoreAllMocks();
});

describe('loader del chat web', () => {
  it('postea init al iframe con el origen del chat, nunca con *', () => {
    load();
    const frame = iframe();
    const post = vi.spyOn(frame.contentWindow as Window, 'postMessage').mockImplementation(() => {});
    frame.dispatchEvent(new Event('load'));

    expect(post).toHaveBeenCalledTimes(1);
    const [message, target] = post.mock.calls[0];
    expect(target).toBe(ORIGIN);
    expect(target).not.toBe('*');
    expect(message).toMatchObject({
      source: 'atentina-chat',
      v: 1,
      type: 'init',
      page: location.origin + location.pathname,
    });
  });

  it('ignora mensajes de otro origen o de otra ventana', () => {
    load();
    const frame = iframe();
    frame.dispatchEvent(new Event('load'));
    expect(document.querySelector('button')).toBeNull();

    for (const [origin, source] of [
      ['https://evil.example', frame.contentWindow],
      [ORIGIN, window],
    ] as const) {
      window.dispatchEvent(
        new MessageEvent('message', {
          origin,
          source: source as unknown as MessageEventSource,
          data: { source: 'atentina-chat', v: 1, type: 'ready', color: '#123456', position: 'right', title: 'X' },
        }),
      );
    }
    expect(document.querySelector('button')).toBeNull();

    ready({});
    const bubble = document.querySelector('button') as HTMLButtonElement;
    expect(bubble).not.toBeNull();
    expect(bubble.title).toBe('Hola');
    expect(bubble.style.getPropertyValue('background-color')).toBe('rgb(18, 52, 86)');
    expect(bubble.style.getPropertyValue('left')).toBe('20px');
  });

  it('no se carga dos veces con el mismo snippet', () => {
    load();
    expect(document.querySelectorAll('iframe')).toHaveLength(1);
    load();
    expect(document.querySelectorAll('iframe')).toHaveLength(1);
    expect(document.querySelectorAll('button')).toHaveLength(0);
  });

  it('el loader cierra el panel con Escape', () => {
    load();
    const frame = iframe();
    frame.dispatchEvent(new Event('load'));
    ready({});
    const bubble = document.querySelector('button') as HTMLButtonElement;
    bubble.click();
    expect(frame.style.getPropertyValue('display')).toBe('block');
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(frame.style.getPropertyValue('display')).toBe('none');
  });
});
