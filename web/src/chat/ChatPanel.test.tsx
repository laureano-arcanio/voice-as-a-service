import { render, screen } from '@testing-library/react';
import { useExternalStoreRuntime, type ThreadMessageLike } from '@assistant-ui/react';
import { describe, expect, it } from 'vitest';
import { ChatPanel } from './ChatPanel';

function Harness({ messages }: { messages: ThreadMessageLike[] }) {
  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages,
    onNew: async () => {},
    convertMessage: (message) => message,
  });
  return (
    <ChatPanel
      data={{ found: true, available: true, title: 'Daniela', welcome_text: 'Hola', home_url: 'https://atentina.com.ar' }}
      runtime={runtime}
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
});
