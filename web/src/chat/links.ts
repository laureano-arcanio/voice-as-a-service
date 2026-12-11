// Enlaces http(s) dentro del texto del modelo. Solo http(s): `javascript:`/`data:` quedan texto.

export interface Segment {
  text: string;
  href?: string;
}

const URL_RE = /https?:\/\/[^\s<>"'`]+/gi;

function safeHttp(url: string): string | null {
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : null;
  } catch {
    return null;
  }
}

/** Corta la puntuacion que queda pegada al final de un enlace ("mirá https://x.com."). */
function trimUrl(url: string): string {
  let end = url.length;
  while (end > 0 && /[.,;:!?]/.test(url[end - 1])) end -= 1;
  if (url[end - 1] === ')' && !url.slice(0, end).includes('(')) end -= 1;
  return url.slice(0, end);
}

export function segments(text: string): Segment[] {
  const out: Segment[] = [];
  let last = 0;
  for (const match of text.matchAll(URL_RE)) {
    const index = match.index ?? 0;
    const raw = match[0];
    const url = trimUrl(raw);
    const href = safeHttp(url);
    if (index > last) out.push({ text: text.slice(last, index) });
    out.push(href ? { text: url, href } : { text: raw });
    if (url.length < raw.length) out.push({ text: raw.slice(url.length) });
    last = index + raw.length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out;
}

