import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { segments } from './links';
import { ChatText } from './text';

describe('texto del modelo', () => {
  it('solo hace enlace lo http(s), en pestana nueva y sin opener', () => {
    render(<ChatText text="Mirá https://atentina.com.ar/chat" />);
    const link = screen.getByRole('link');
    expect(link).toHaveAttribute('href', 'https://atentina.com.ar/chat');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
  });

  it('deja javascript: y data: como texto', () => {
    const { container } = render(<ChatText text="javascript:alert(1) y data:text/html,<b>x</b>" />);
    expect(screen.queryByRole('link')).toBeNull();
    expect(container.textContent).toContain('javascript:alert(1)');
    expect(container.textContent).toContain('data:text/html');
  });

  it('conserva los saltos de linea y la puntuacion despues del enlace', () => {
    expect(segments('uno\ndos https://x.com.')).toEqual([
      { text: 'uno\ndos ' },
      { text: 'https://x.com', href: 'https://x.com/' },
      { text: '.' },
    ]);
  });
});
