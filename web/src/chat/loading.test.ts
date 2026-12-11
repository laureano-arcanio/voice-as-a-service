import { describe, expect, it, vi } from 'vitest';
import { renderLoadError, renderLoading } from './loading';

function root(): HTMLElement {
  return document.createElement('div');
}

describe('cargador del chat', () => {
  it('muestra rol status, texto y el color del widget', () => {
    const host = root();
    renderLoading(host, { color: '#0f766e' });
    const box = host.querySelector('.chat-loading') as HTMLElement;
    expect(box).toHaveAttribute('role', 'status');
    expect(box).toHaveTextContent('Cargando…');
    expect(box.style.getPropertyValue('--chat-accent')).toBe('#0f766e');
    expect(host.querySelector('.chat-loading-ring')).not.toBeNull();
  });

  it('ignora un color invalido', () => {
    const host = root();
    renderLoading(host, { color: 'red; background: url(x)' });
    const box = host.querySelector('.chat-loading') as HTMLElement;
    expect(box.style.getPropertyValue('--chat-accent')).toBe('');
  });

  it('la X llama a onClose y sin onClose no hay X', () => {
    const onClose = vi.fn();
    const host = root();
    renderLoading(host, { onClose });
    (host.querySelector('[aria-label="Cerrar chat"]') as HTMLElement).click();
    expect(onClose).toHaveBeenCalledOnce();

    const without = root();
    renderLoading(without, {});
    expect(without.querySelector('[aria-label="Cerrar chat"]')).toBeNull();
  });
});

describe('error de carga', () => {
  it('muestra el boton Reintentar y avisa que hay que recargar en el segundo intento', () => {
    const onRetry = vi.fn();
    const host = root();
    renderLoadError(host, { onRetry });
    expect(host).toHaveTextContent('No se pudo cargar el chat.');
    (host.querySelector('.chat-loading-retry') as HTMLElement).click();
    expect(onRetry).toHaveBeenCalledOnce();

    const again = root();
    renderLoadError(again, { onRetry, retryFailed: true });
    expect(again).toHaveTextContent('Recargá la página.');
  });

  it('la X del error tambien cierra', () => {
    const onClose = vi.fn();
    const host = root();
    renderLoadError(host, { onRetry: () => {}, onClose });
    (host.querySelector('[aria-label="Cerrar chat"]') as HTMLElement).click();
    expect(onClose).toHaveBeenCalledOnce();
  });
});
