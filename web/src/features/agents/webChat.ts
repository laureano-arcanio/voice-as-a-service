import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import type { WebWidgetIn, WebWidgetPatch } from '@/api/types';
import { agentKeys } from './api';

// Chat web embebible del agente (docs/features/CHAT_WEB.md).

const key = (agentId: string) => ['agents', 'web-chat', agentId] as const;
const path = (agentId: string) => ({ params: { path: { agent_id: agentId } } });

export function useWebChat(agentId: string) {
  return useQuery({
    queryKey: key(agentId),
    queryFn: () => unwrap(api.GET('/api/v1/agents/{agent_id}/web-widget', path(agentId))),
  });
}

function useRefresh(agentId: string) {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: key(agentId) });
    // La lista de agentes trae `published.web_chat` (columna "Publicado en").
    void qc.invalidateQueries({ queryKey: [...agentKeys.all, 'list'] });
  };
}

export function useCreateWebChat(agentId: string) {
  const refresh = useRefresh(agentId);
  return useMutation({
    mutationFn: (body: WebWidgetIn) =>
      unwrap(api.POST('/api/v1/agents/{agent_id}/web-widget', { ...path(agentId), body })),
    onSuccess: refresh,
  });
}

export function useUpdateWebChat(agentId: string) {
  const refresh = useRefresh(agentId);
  return useMutation({
    mutationFn: (body: WebWidgetPatch) =>
      unwrap(api.PATCH('/api/v1/agents/{agent_id}/web-widget', { ...path(agentId), body })),
    onSuccess: refresh,
  });
}

export function useRotateWebChat(agentId: string) {
  const refresh = useRefresh(agentId);
  return useMutation({
    mutationFn: () => unwrap(api.POST('/api/v1/agents/{agent_id}/web-widget/rotate', path(agentId))),
    onSuccess: refresh,
  });
}

export function useDeleteWebChat(agentId: string) {
  const refresh = useRefresh(agentId);
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/agents/{agent_id}/web-widget', path(agentId))),
    onSuccess: refresh,
  });
}

/** Imagen del encabezado (PNG, JPG o WebP): el server la recorta y la achica. */
export function useSetWebChatImage(agentId: string) {
  const refresh = useRefresh(agentId);
  return useMutation({
    mutationFn: (file: File) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/web-widget/image', {
          ...path(agentId),
          body: { file: file as unknown as string },
          bodySerializer: (body) => {
            const form = new FormData();
            form.append('file', body.file as unknown as File);
            return form;
          },
        }),
      ),
    onSuccess: refresh,
  });
}

export function useRemoveWebChatImage(agentId: string) {
  const refresh = useRefresh(agentId);
  return useMutation({
    mutationFn: () => unwrap(api.DELETE('/api/v1/agents/{agent_id}/web-widget/image', path(agentId))),
    onSuccess: refresh,
  });
}

// ---------- dominios permitidos: la misma validación que app/services/web_widgets.py ----------

const DOMAIN_RE = /^(\*\.)?([a-z0-9-]{1,63}\.)+[a-z0-9-]{2,63}$/;
const LOCALHOST_RE = /^localhost:\d{2,5}$/;
const SCHEME_RE = /^[a-z][a-z0-9+.-]*:\/\//;
const IPV4_RE = /^\d+(\.\d+){3}$/;

function isIp(host: string): boolean {
  return IPV4_RE.test(host) || (host.includes(':') && /^[0-9a-f:.]+$/i.test(host));
}

function isAscii(text: string): boolean {
  return [...text].every((char) => char.charCodeAt(0) <= 127);
}

function toAscii(host: string): string | null {
  try {
    // El parser del navegador convierte los IDN a punycode.
    return new URL(`http://${host}`).hostname;
  } catch {
    return null;
  }
}

/** Minúsculas, solo host (y puerto si es `localhost`), IDN a punycode. null si no es válido.
 *  Copia de `_normalize_origin`: la API vuelve a validar y devuelve 422 con `allowed_origins.<i>`. */
export function normalizeOrigin(raw: string): string | null {
  let value = raw.trim().toLowerCase();
  if (!value) return null;
  if (SCHEME_RE.test(value)) {
    let url: URL;
    try {
      url = new URL(value);
    } catch {
      return null;
    }
    if ((url.protocol !== 'http:' && url.protocol !== 'https:') || !url.hostname) return null;
    value = url.hostname === 'localhost' && url.port ? `localhost:${url.port}` : url.hostname;
  }
  let head = '';
  if (value.startsWith('*.')) {
    head = '*.';
    value = value.slice(2);
  }
  if (!value) return null;
  // Un puerto solo vale con localhost (sin esquema, el server no lo acepta).
  if (value.includes(':') && !LOCALHOST_RE.test(value)) return null;
  // Sin esquema no se acepta ruta ni separadores (el server lo rechaza igual).
  if (/[\s/;?#'"`]/.test(value)) return null;
  if (!isAscii(value)) {
    const ascii = toAscii(value);
    if (!ascii) return null;
    value = ascii;
  }
  const full = head + value;
  if (!head && LOCALHOST_RE.test(full)) return full;
  if (isIp(value) || !DOMAIN_RE.test(full)) return null;
  return full;
}

/** Normaliza la lista y devuelve los problemas por posición (1-based) para mostrarlos.
 *  Valida solo sintaxis: los dominios públicos (PSL) los valida la API al guardar. */
export function normalizeOrigins(values: string[]): { origins: string[]; errors: string[] } {
  const origins: string[] = [];
  const errors: string[] = [];
  values.forEach((raw, i) => {
    const value = normalizeOrigin(raw);
    if (value === null) errors.push(`Dominio ${i + 1}: «${raw.trim()}» no es un dominio válido.`);
    else if (!origins.includes(value)) origins.push(value);
  });
  if (origins.length > 20) errors.push('Hasta 20 dominios permitidos.');
  return { origins, errors };
}
