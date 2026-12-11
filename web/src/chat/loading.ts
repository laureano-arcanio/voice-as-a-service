// Cargador y error de carga del iframe. Modulo aparte de main.ts para poder testearlo sin
// ejecutar el bootstrap. DOM con createElement/textContent: nada de innerHTML.

export interface LoadingOptions {
  color?: string;
  onClose?: () => void;
}

export interface LoadErrorOptions {
  onRetry: () => void;
  onClose?: () => void;
  /** Segundo intento: algunos navegadores guardan la falla del import() y hay que recargar. */
  retryFailed?: boolean;
}

const COLOR_RE = /^#[0-9a-f]{6}$/i;

function closeButton(onClose: () => void): HTMLButtonElement {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'chat-loading-close';
  button.setAttribute('aria-label', 'Cerrar chat');
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('width', '18');
  svg.setAttribute('height', '18');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', 'M6 6l12 12M18 6L6 18');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '2');
  path.setAttribute('stroke-linecap', 'round');
  svg.appendChild(path);
  button.appendChild(svg);
  button.addEventListener('click', onClose);
  return button;
}

function base(root: HTMLElement, className: string, color?: string): HTMLDivElement {
  root.replaceChildren();
  const box = document.createElement('div');
  box.className = className;
  // El color del widget solo si es un hex valido; si no, queda el gris por defecto del CSS.
  if (color && COLOR_RE.test(color)) box.style.setProperty('--chat-accent', color);
  return box;
}

export function renderLoading(root: HTMLElement, options: LoadingOptions = {}): void {
  const box = base(root, 'chat-loading', options.color);
  box.setAttribute('role', 'status');
  box.setAttribute('aria-live', 'polite');
  const ring = document.createElement('div');
  ring.className = 'chat-loading-ring';
  ring.setAttribute('aria-hidden', 'true');
  const text = document.createElement('p');
  text.className = 'chat-loading-text';
  text.textContent = 'Cargando…';
  box.append(ring, text);
  if (options.onClose) box.append(closeButton(options.onClose));
  root.append(box);
}

export function renderLoadError(root: HTMLElement, options: LoadErrorOptions): void {
  const box = base(root, 'chat-loading chat-loading-error', undefined);
  box.setAttribute('role', 'alert');
  const text = document.createElement('p');
  text.className = 'chat-loading-text';
  text.textContent = options.retryFailed
    ? 'No se pudo cargar el chat. Recargá la página.'
    : 'No se pudo cargar el chat.';
  const retry = document.createElement('button');
  retry.type = 'button';
  retry.className = 'chat-loading-retry';
  retry.textContent = 'Reintentar';
  retry.addEventListener('click', options.onRetry);
  box.append(text, retry);
  if (options.onClose) box.append(closeButton(options.onClose));
  root.append(box);
}
