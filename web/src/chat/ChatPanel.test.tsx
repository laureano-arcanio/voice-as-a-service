import { render, screen } from '@testing-library/react';
import { useExternalStoreRuntime, type ThreadMessageLike } from '@assistant-ui/react';
import { describe, expect, it } from 'vitest';
import type { ChatData } from './protocol';
import { ChatPanel } from './ChatPanel';

function Harness({
  messages = [],
  data = {},
  loading = false,
  onClose,
}: {
  messages?: ThreadMessageLike[];
  data?: Partial<ChatData>;
  loading?: boolean;
  onClose?: () => void;
}) {
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages,
    onNew: async () => {},
    convertMessage: (message) => message,
  });
  return (
    <ChatPanel
      data={{ found: true, available: true, title: 'Daniela', opening: 'Hola', ...data }}
      runtime={runtime}
      loading={loading}
      onClose={onClose}
    />
  );
}

describe('panel del chat', () => {
  it('muestra la bienvenida y los dos roles', () => {
    render(
      <Harness
        messages={[
          { id: 'welcome', role: 'assistant', content: [{ type: 'text', text: 'Hola, ¿en qué te ayudo?' }] },
          { id: 'user-1', role: 'user', content: [{ type: 'text', text: '¿Atendés los sábados?' }] },
          {
            id: 'assistant-1',
            role: 'assistant',
            content: [{ type: 'text', text: 'Sí, de 9 a 13.' }],
            status: { type: 'complete', reason: 'stop' },
          },
        ]}
      />,
    );
    expect(screen.getByText('Hola, ¿en qué te ayudo?')).toBeInTheDocument();
    expect(screen.getByText('¿Atendés los sábados?')).toBeInTheDocument();
    expect(screen.getByText('Sí, de 9 a 13.')).toBeInTheDocument();
  });

  it('muestra imágenes y videos debajo del mensaje y avisa si no están disponibles', () => {
    const { container } = render(
      <Harness
        messages={[
          {
            id: 'assistant-1',
            role: 'assistant',
            content: [
              { type: 'text', text: 'Mirá estas fotos' },
              {
                type: 'data-media',
                data: [
                  {
                    type: 'image',
                    url: '/api/v1/public/web-widgets/tok/media/m1?e=1&s=x',
                    caption: 'La fachada',
                    available: true,
                  },
                  {
                    type: 'video',
                    url: '/api/v1/public/web-widgets/tok/media/m2?e=1&s=x',
                    caption: 'Demo',
                    available: true,
                  },
                  { type: 'image', url: null, caption: 'Vencida', available: false },
                  { type: 'video', url: null, caption: null, available: false },
                ],
              },
            ],
            status: { type: 'complete', reason: 'stop' },
          },
        ]}
      />,
    );
    expect(screen.getByText('Mirá estas fotos')).toBeInTheDocument();
    const img = container.querySelector('.chat-media img');
    expect(img).toHaveAttribute('src', '/api/v1/public/web-widgets/tok/media/m1?e=1&s=x');
    expect(img).toHaveAttribute('loading', 'lazy');
    expect(img).toHaveAttribute('alt', 'La fachada');
    const video = container.querySelector('.chat-media video');
    expect(video).toHaveAttribute('src', '/api/v1/public/web-widgets/tok/media/m2?e=1&s=x');
    expect(video).toHaveAttribute('preload', 'metadata');
    expect(video?.hasAttribute('controls')).toBe(true);
    expect(screen.getByText('La fachada')).toBeInTheDocument();
    expect(screen.getByText('Demo')).toBeInTheDocument();
    expect(screen.getByText('Imagen no disponible')).toBeInTheDocument();
    expect(screen.getByText('Video no disponible')).toBeInTheDocument();
  });

  it('no tiene contador ni "con Atentina" y no muestra pie sin privacidad', () => {
    const { container } = render(<Harness />);
    expect(container.querySelector('.chat-counter')).toBeNull();
    expect(screen.queryByText(/\/1000/)).toBeNull();
    expect(screen.queryByText(/con Atentina/)).toBeNull();
    expect(container.querySelector('.chat-foot')).toBeNull();
  });

  it('con privacidad muestra solo el pie "Privacidad"', () => {
    const { container } = render(<Harness data={{ privacy_url: 'https://mitienda.com.ar/privacidad' }} />);
    expect(screen.getByRole('link', { name: 'Privacidad' })).toHaveAttribute(
      'href',
      'https://mitienda.com.ar/privacidad',
    );
    expect(container.querySelector('.chat-foot')?.textContent).toBe('Privacidad');
  });

  it('con loading muestra el cargador en lugar del hilo y la X del encabezado', () => {
    const { container } = render(<Harness loading onClose={() => {}} />);
    const loading = container.querySelector('.chat-loading');
    expect(loading).toHaveAttribute('role', 'status');
    expect(loading).toHaveTextContent('Cargando…');
    expect(screen.queryByText('Hola')).toBeNull();
    expect(screen.getByRole('button', { name: 'Cerrar chat' })).toBeInTheDocument();
  });
});
