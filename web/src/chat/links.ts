// Enlaces seguros del texto del modelo. Solo http(s): `javascript:`/`data:` quedan texto.

export function safeHttp(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : null;
  } catch {
    return null;
  }
}
