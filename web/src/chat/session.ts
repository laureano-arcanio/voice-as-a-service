// Sesion del visitante del chat web (docs/features/CHAT_WEB.md). El JWT vive en localStorage
// dentro de try/catch (Safari, modo privado e iframes particionados lo bloquean) con respaldo en
// memoria: sin storage el chat anda hasta recargar. Una clave por widget.

const PREFIX = 'atentina-chat:';
const memory = new Map<string, string>();
let storage: Storage | null | undefined;

function key(widgetToken: string): string {
  return `${PREFIX}${widgetToken}`;
}

/** `localStorage` si se puede usar; null si el navegador lo bloquea (se prueba una vez). */
function local(): Storage | null {
  if (storage !== undefined) return storage;
  try {
    const probe = `${PREFIX}__probe__`;
    window.localStorage.setItem(probe, '1');
    window.localStorage.removeItem(probe);
    storage = window.localStorage;
  } catch {
    storage = null;
  }
  return storage;
}

export function readSession(widgetToken: string): string | null {
  if (!widgetToken) return null;
  const store = local();
  if (store) {
    try {
      const value = store.getItem(key(widgetToken));
      if (value) return value;
    } catch {
      storage = null;
    }
  }
  return memory.get(key(widgetToken)) ?? null;
}

export function saveSession(widgetToken: string, sessionToken: string): void {
  if (!widgetToken || !sessionToken) return;
  memory.set(key(widgetToken), sessionToken);
  const store = local();
  if (!store) return;
  try {
    store.setItem(key(widgetToken), sessionToken);
  } catch {
    storage = null;
  }
}

export function clearSession(widgetToken: string): void {
  if (!widgetToken) return;
  memory.delete(key(widgetToken));
  const store = local();
  if (!store) return;
  try {
    store.removeItem(key(widgetToken));
  } catch {
    storage = null;
  }
}

/** Solo tests: olvida lo guardado en memoria y la deteccion de `localStorage`. */
export function __resetSessionStore(): void {
  memory.clear();
  storage = undefined;
}
