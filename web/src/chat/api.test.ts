import { describe, expect, it, vi } from 'vitest';
import { ChatApi, ChatApiError, SseParser } from './api';

const encoder = new TextEncoder();

function streamResponse(chunks: string[], status = 200): Response {
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
      controller.close();
    },
  });
  return { ok: status >= 200 && status < 300, status, body } as unknown as Response;
}

describe('SseParser', () => {
  it('arma los eventos partidos entre chunks e ignora los pings', () => {
    const parser = new SseParser();
    expect(parser.feed('event: delta\nda')).toEqual([]);
    const events = parser.feed(
      'ta: {"text":"Hola"}\n\n: ping\n\nevent: done\ndata: {"message":"Hola mundo","ended":false}\n\n',
    );
    expect(events).toEqual([
      { event: 'delta', data: { text: 'Hola' } },
      { event: 'done', data: { message: 'Hola mundo', ended: false } },
    ]);
  });

  it('cierra un evento que no termina con linea en blanco', () => {
    const parser = new SseParser();
    expect(parser.feed('event: delta\ndata: {"text":"final"}')).toEqual([]);
    expect(parser.end()).toEqual([{ event: 'delta', data: { text: 'final' } }]);
  });
});

describe('ChatApi.send', () => {
  it('muestra los deltas y reemplaza por el mensaje final', async () => {
    const api = new ChatApi('/api', 'tok', async () =>
      streamResponse([
        'event: delta\ndata: {"text":"Ho"}\n\nevent: del',
        'ta\ndata: {"text":"la"}\n\n: ping\n\n',
        'event: done\ndata: {"message":"Hola","ended":false}\n\n',
      ]),
    );
    const deltas: string[] = [];
    let final = '';
    await api.send('jwt', 'hola', {
      onDelta: (text) => deltas.push(text),
      onDone: (text) => {
        final = text;
      },
    });
    expect(deltas).toEqual(['Ho', 'la']);
    expect(final).toBe('Hola');
  });

  it('lanza el error del stream', async () => {
    const api = new ChatApi('/api', 'tok', async () =>
      streamResponse(['event: error\ndata: {"code":"unavailable","detail":"No disponible"}\n\n']),
    );
    const failure = await api.send('jwt', 'hola', { onDelta: () => {}, onDone: () => {} }).catch((error) => error);
    expect(failure).toBeInstanceOf(ChatApiError);
    expect(failure.status).toBe(503);
    expect(failure.code).toBe('unavailable');
  });

  it('trata un stream cortado sin done como error del turno', async () => {
    const api = new ChatApi('/api', 'tok', async () =>
      streamResponse(['event: delta\ndata: {"text":"Ho"}\n\n']),
    );
    const failure = await api.send('jwt', 'hola', { onDelta: () => {}, onDone: () => {} }).catch((error) => error);
    expect(failure).toBeInstanceOf(ChatApiError);
    expect(failure.code).toBe('unavailable');
  });

  it('traduce una sesion vencida a sessionLost', async () => {
    const api = new ChatApi('/api', 'tok', async () =>
      new Response(JSON.stringify({ detail: 'Sesión inválida', code: 'session_invalid' }), {
        status: 401,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
    const failure = await api.send('jwt', 'hola', { onDelta: () => {}, onDone: () => {} }).catch((error) => error);
    expect(failure).toBeInstanceOf(ChatApiError);
    expect(failure.status).toBe(401);
    expect(failure.sessionLost).toBe(true);
  });

  it('retoma con GET messages y el Bearer del visitante', async () => {
    const request = vi.fn(async () =>
      new Response(
        JSON.stringify({ messages: [{ role: 'user', text: 'hola', at: null }], closed: false, busy: false }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const api = new ChatApi('/api', 'tok', request);
    const transcript = await api.transcript('jwt');
    expect(transcript.messages).toEqual([{ role: 'user', text: 'hola', at: null }]);
    expect(request).toHaveBeenCalledWith('/api/tok/messages', { headers: { Authorization: 'Bearer jwt' } });
  });
});
