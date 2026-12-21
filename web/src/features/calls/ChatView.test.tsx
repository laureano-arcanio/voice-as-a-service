import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import type { ChatMessage, ConversationMedia } from '@/api/types';
import { renderWithProviders } from '@/test/render';
import { ChatView } from './ChatView';

describe('ChatView: traza de herramientas', () => {
  it('muestra la herramienta con estado, argumentos y resultado, y el tope de vueltas', () => {
    const messages = [
      {
        role: 'assistant',
        text: 'Tenés turno el lunes.',
        llm: [
          { kind: 'turno', input: '', ms: 300, output: '' },
          {
            kind: 'herramienta',
            input: 'consultar_turnos {"fecha": "2026-10-27"}',
            ms: 120,
            output: '{"ok": true, "data": {"turnos": ["10:00"]}}',
            tool: { slug: 'consultar_turnos', type: 'http', revision: 3, ok: true, status: 200, ms: 118 },
          },
          { kind: 'control', input: 'reservar', ms: 0, output: 'tope de 3 vueltas con herramientas' },
        ],
      },
    ] as ChatMessage[];
    renderWithProviders(<ChatView messages={messages} showLlm />);
    expect(screen.getByText(/1 llamada al modelo, 1 herramienta,/)).toBeInTheDocument();
    expect(screen.getByText('consultar_turnos')).toBeInTheDocument();
    expect(screen.getByText('Funcionó')).toBeInTheDocument();
    expect(screen.getByText('HTTP 200')).toBeInTheDocument();
    expect(screen.getByText(/"fecha": "2026-10-27"/)).toBeInTheDocument();
    expect(screen.getByText('tope de 3 vueltas con herramientas')).toBeInTheDocument();
  });

  it('las herramientas de la plataforma del turno se leen aparte del texto', () => {
    const messages = [
      {
        role: 'assistant',
        text: 'Listo, te paso.',
        llm: [
          {
            kind: 'turno',
            input: 'pasame con ventas',
            ms: 400,
            output: 'Listo, te paso.\n[{"tool": "transfer_call", "arguments": "{\\"area\\": \\"ventas\\"}"}]',
          },
        ],
      },
    ] as ChatMessage[];
    renderWithProviders(<ChatView messages={messages} showLlm />);
    expect(screen.getByText('Listo, te paso.', { selector: 'pre' })).toBeInTheDocument();
    expect(screen.getByText('transfer_call')).toBeInTheDocument();
    expect(screen.getByText(/area: "ventas"/)).toBeInTheDocument();
  });
});

describe('ChatView: teclas marcadas', () => {
  it('el mensaje con dtmf es un renglón chico con quién marcó, no una burbuja', () => {
    const messages = [
      { role: 'user', text: 'Hola', handoff_leg: null },
      { role: 'user', text: 'Marcó 123', dtmf: '123' },
      { role: 'assistant', text: 'Hola, soy Juan', person: 'Juan', handoff_leg: 'leg-1' },
      { role: 'user', text: 'Marcó 2', dtmf: '2', handoff_leg: 'leg-1' },
      { role: 'assistant', text: 'Marcó 9', dtmf: '9', person: 'Juan', handoff_leg: 'leg-1' },
    ] as ChatMessage[];
    const { container } = renderWithProviders(<ChatView messages={messages} userLabel="Quien llamó" />);
    const rows = [...container.querySelectorAll('.chat-dtmf')].map((el) => el.textContent);
    expect(rows).toEqual(['Quien llamó marcó 123', 'Quien llamó marcó 2', 'Juan marcó 9']);
    expect(container.querySelectorAll('.bubble')).toHaveLength(2);
    // Las teclas dentro del tramo no lo cortan: un solo separador "Llamada con Juan".
    expect(screen.getAllByRole('separator')).toHaveLength(1);
  });
});

describe('ChatView: eco del dueño (coexistencia)', () => {
  it('se firma Dueño, no como persona del equipo', () => {
    renderWithProviders(
      <ChatView
        messages={[
          { role: 'user', text: '¿Me llamás?' },
          { role: 'assistant', text: 'Te llamo en un rato', person: 'Dueño', owner: true },
        ]}
      />,
    );
    expect(screen.getByText('Dueño')).toBeInTheDocument();
    expect(screen.queryByText('Dueño (equipo)')).not.toBeInTheDocument();
  });
});

describe('ChatView: Markdown (chat web)', () => {
  it('muestra el Markdown del agente y deja el del visitante como texto', () => {
    const messages = [
      { role: 'user', text: '**yo**' },
      { role: 'assistant', text: '**hola**\n\n- uno' },
    ] as ChatMessage[];
    const { container } = renderWithProviders(<ChatView messages={messages} markdown />);
    expect(container.querySelectorAll('strong')).toHaveLength(1);
    expect(container.querySelector('li')?.textContent).toBe('uno');
    expect(container.textContent).toContain('**yo**');
  });
});

describe('ChatView: medios de las herramientas', () => {
  const base: ConversationMedia = {
    id: 'm1',
    type: 'image',
    mime: 'image/jpeg',
    caption: 'La fachada',
    width: 10,
    height: 20,
    duration_ms: null,
    status: 'ok',
    available: true,
  };
  const video: ConversationMedia = {
    ...base,
    id: 'm2',
    type: 'video',
    mime: 'video/mp4',
    caption: null,
    duration_ms: 1000,
    status: 'enviado',
  };
  const expired: ConversationMedia = { ...base, id: 'm3', available: false };
  const rejected: ConversationMedia = {
    ...base,
    id: 'm4',
    type: null,
    mime: null,
    caption: null,
    status: 'rechazado',
    available: false,
  };
  const failed: ConversationMedia = { ...base, id: 'm5', status: 'fallido', available: false };

  it('muestra miniaturas de imagen y video, con caption, y no disponible si venció', () => {
    const messages = [{ role: 'assistant', text: 'Mirá.', media: ['m1', 'm2', 'm3'] }] as ChatMessage[];
    const { container } = renderWithProviders(
      <ChatView messages={messages} conversationId="c-1" media={[base, video, expired]} />,
    );
    const img = container.querySelector('img');
    expect(img).toHaveAttribute('src', '/api/v1/calls/c-1/media/m1');
    expect(img).toHaveAttribute('alt', 'La fachada');
    expect(img).toHaveAttribute('loading', 'lazy');
    const mediaVideo = container.querySelector('video');
    expect(mediaVideo).toHaveAttribute('src', '/api/v1/calls/c-1/media/m2');
    expect(mediaVideo).toHaveAttribute('preload', 'metadata');
    expect(mediaVideo).toHaveAttribute('controls');
    expect(screen.getByText('La fachada')).toBeInTheDocument();
    expect(screen.getByText('Imagen no disponible')).toBeInTheDocument();
  });

  it('muestra el estado si se rechazó o falló el envío', () => {
    const messages = [{ role: 'assistant', text: 'Mirá.', media: ['m4', 'm5'] }] as ChatMessage[];
    renderWithProviders(<ChatView messages={messages} conversationId="c-1" media={[rejected, failed]} />);
    expect(screen.getByText('Medio no disponible (rechazado)')).toBeInTheDocument();
    expect(screen.getByText('Imagen no disponible (falló el envío)')).toBeInTheDocument();
  });

  it('muestra la imagen aunque haya fallado el envío, con su aviso', () => {
    const messages = [{ role: 'assistant', text: 'Mirá.', media: ['m6'] }] as ChatMessage[];
    const failedAvailable: ConversationMedia = {
      ...base,
      id: 'm6',
      status: 'fallido',
      caption: 'La fachada',
    };
    renderWithProviders(
      <ChatView messages={messages} conversationId="c-1" media={[failedAvailable]} />,
    );
    expect(screen.getByRole('img')).toHaveAttribute('src', '/api/v1/calls/c-1/media/m6');
    expect(screen.getByText('Falló el envío')).toBeInTheDocument();
  });

  it('ignora los ids sin medio en la conversación', () => {
    const messages = [{ role: 'assistant', text: 'Mirá.', media: ['otro'] }] as ChatMessage[];
    const { container } = renderWithProviders(
      <ChatView messages={messages} conversationId="c-1" media={[base]} />,
    );
    expect(container.querySelector('.bubble-media')).toBeNull();
  });
});
