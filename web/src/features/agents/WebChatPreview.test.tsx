import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { WebChatPreview } from './WebChatPreview';

describe('vista previa del chat web', () => {
  it('la version del agente cambia el src del iframe', () => {
    const { rerender } = render(
      <WebChatPreview pageUrl="https://panel.test/chat/w/abc123" version={1} draft={{ title: 'Chat' }} />,
    );
    const frame = document.querySelector('iframe') as HTMLIFrameElement;
    expect(frame.src).toContain('preview=1');
    expect(frame.src).toContain('v=1');

    rerender(<WebChatPreview pageUrl="https://panel.test/chat/w/abc123" version={2} draft={{ title: 'Chat' }} />);
    expect((document.querySelector('iframe') as HTMLIFrameElement).src).toContain('v=2');
  });
});
