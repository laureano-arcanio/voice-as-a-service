import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { ChatText } from './text';

describe('texto del modelo (Markdown)', () => {
  it('renderiza negrita, lista y tabla', () => {
    const { container } = render(
      <ChatText text={'**hola**\n\n- uno\n- dos\n\n| a | b |\n|---|---|\n| 1 | 2 |'} />,
    );
    expect(container.querySelector('strong')?.textContent).toBe('hola');
    expect(container.querySelectorAll('li')).toHaveLength(2);
    expect(container.querySelector('.chat-md-table table td')?.textContent).toBe('1');
  });

  it('hace enlace lo http(s), en pestana nueva y sin opener, tambien suelto', () => {
    render(<ChatText text="Mirá https://atentina.com.ar/chat y [esto](http://x.com/a)" />);
    const links = screen.getAllByRole('link');
    expect(links).toHaveLength(2);
    expect(links[0]).toHaveAttribute('href', 'https://atentina.com.ar/chat');
    for (const l of links) {
      expect(l).toHaveAttribute('target', '_blank');
      expect(l).toHaveAttribute('rel', 'noopener noreferrer');
    }
  });

  it('deja javascript: y data: como texto', () => {
    const { container } = render(<ChatText text="[x](javascript:alert(1)) y [y](data:text/html,hola)" />);
    expect(screen.queryByRole('link')).toBeNull();
    expect(container.textContent).toContain('x');
    expect(container.textContent).toContain('y');
  });

  it('no carga imagenes: enlace si es http(s), texto alternativo si no', () => {
    const { container } = render(<ChatText text="![logo](https://x.com/a.png) ![otra](data:image/png;base64,AA)" />);
    expect(container.querySelector('img')).toBeNull();
    expect(screen.getByRole('link', { name: 'logo' })).toHaveAttribute('href', 'https://x.com/a.png');
    expect(container.textContent).toContain('otra');
  });

  it('no interpreta HTML crudo', () => {
    const { container } = render(<ChatText text={'<script>alert(1)</script><b onclick="x()">negro</b>'} />);
    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('b')).toBeNull();
  });

  it('un Markdown a medio llegar no rompe', () => {
    const { container } = render(<ChatText text={'**sin cerrar\n\n| a | b |\n|---'} />);
    expect(container.textContent).toContain('sin cerrar');
  });
});
