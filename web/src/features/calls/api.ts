import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import { isLiveStatus } from '@/lib/labels';
import { reportKeys } from '@/features/reports/api';
import type { CallDetail, CallIn } from './types';

export interface CallFilters {
  client_id?: string;
  agent_id?: string;
  campaign_id?: string;
  /** Datos del análisis: `nombre:operador[:valor]`, en AND; con `agent_id`. */
  field?: string[];
  date_from?: string;
  date_to?: string;
}

export interface CallListParams extends CallFilters {
  status?: string[];
  mode?: string[];
  /** true: solo las llamadas de prueba de la landing; false: sin ellas. */
  landing?: boolean;
  /** Llamadas directas: las entrantes que atendió el agente o el equipo, y las de ese usuario. */
  answered_by?: 'agent' | 'team';
  user_id?: string;
  limit: number;
  offset: number;
}

/** Zona del navegador: los dias de los filtros y del grafico son dias locales. */
export const BROWSER_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

export const callKeys = {
  all: ['calls'] as const,
  list: (p: CallListParams) => ['calls', 'list', p] as const,
  detail: (id: string) => ['calls', 'detail', id] as const,
};

export function useCalls(p: CallListParams) {
  return useQuery({
    queryKey: callKeys.list(p),
    queryFn: () => unwrap(api.GET('/api/v1/calls', { params: { query: { ...p, tz: BROWSER_TZ } } })),
    refetchInterval: 2000,
    placeholderData: keepPreviousData,
  });
}

/** URL del WAV de ese mensaje (agent.record_audio): la cookie de sesion viaja sola, mismo origen. */
export function recordingUrl(conversationId: string, n: number): string {
  return `/api/v1/calls/${conversationId}/recordings/${n}`;
}

/** URL de la imagen o el video que devolvio una herramienta: la cookie de sesion viaja sola, mismo origen. */
export function mediaUrl(conversationId: string, mediaId: string): string {
  return `/api/v1/calls/${conversationId}/media/${mediaId}`;
}

/** Grabacion completa de la llamada (opcion del numero): Ogg/Opus estereo. */
export function fullRecordingUrl(conversationId: string): string {
  return `/api/v1/calls/${conversationId}/recording`;
}

export function isCallLive(c: CallDetail | undefined): boolean {
  if (!c || c.whatsapp?.closed_at) return false;
  return c.call ? isLiveStatus(c.call.status) : c.workflow_status === 'active';
}

/** Se puede volver a correr su análisis (POST /calls/{id}/analyze): el agente lo tiene (no es tu propio
 * agente), la llamada no está en curso y la extracción final no está corriendo. */
export function canReanalyze(c: {
  has_analysis?: boolean | null;
  status?: string | null;
  analysis_status?: string | null;
}): boolean {
  return (
    !!c.has_analysis &&
    !isLiveStatus(c.status) &&
    c.analysis_status !== 'pending' &&
    c.analysis_status !== 'running'
  );
}

/** Refresco del detalle: 2 s mientras la extracción final está en la cola (los datos aparecen sin recargar);
 * 1 s en una llamada en curso; 3 s en un chat de WhatsApp activo (los mensajes llegan de a uno y el cliente
 * puede volver a escribir horas despues). */
export function detailRefetchMs(c: CallDetail | undefined): number | false {
  if (c?.analysis_status === 'pending' || c?.analysis_status === 'running') return 2000;
  if (!isCallLive(c)) return false;
  return c?.whatsapp ? 3000 : 1000;
}

export function useCallDetail(id: string | undefined) {
  return useQuery({
    queryKey: callKeys.detail(id ?? ''),
    queryFn: () =>
      unwrap(api.GET('/api/v1/calls/{conversation_id}', { params: { path: { conversation_id: id! } } })),
    enabled: !!id,
    refetchInterval: (q) => detailRefetchMs(q.state.data),
  });
}

export function useStartCall() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: CallIn) => unwrap(api.POST('/api/v1/calls', { body })),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: callKeys.all });
      void qc.invalidateQueries({ queryKey: reportKeys.all });
      void qc.invalidateQueries({ queryKey: ['clients'] });
    },
  });
}

/** Borra conversaciones (solo admin): la llamada con su consumo del mes, el hilo y los
 * mensajes de WhatsApp, el chat web y las grabaciones. Los ids inexistentes se ignoran.
 * `extraKeys` refresca además las listas de la pantalla que borra (Chat web, Mensajes). */
export function useDeleteConversations(extraKeys: readonly (readonly unknown[])[] = []) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) => unwrap(api.POST('/api/v1/calls/bulk-delete', { body: { ids } })),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: callKeys.all });
      void qc.invalidateQueries({ queryKey: reportKeys.all });
      void qc.invalidateQueries({ queryKey: ['clients'] });
      for (const key of extraKeys) void qc.invalidateQueries({ queryKey: key });
    },
  });
}

/** Corta una llamada en curso (cuelga a la otra punta). */
export function useHangUp(conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/calls/{conversation_id}/hangup', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    onSettled: () => void qc.invalidateQueries({ queryKey: callKeys.all }),
  });
}

/** Cierra un chat de WhatsApp: el proximo mensaje del contacto empieza otra conversacion. */
export function useCloseWhatsApp(conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/v1/whatsapp/threads/{conversation_id}/close', {
          params: { path: { conversation_id: conversationId } },
        }),
      ),
    onSettled: () => void qc.invalidateQueries({ queryKey: callKeys.all }),
  });
}

/** Vuelve a correr el análisis de una conversación (solo Admin del cliente): re-extrae los datos y el
 * resumen, pisando los actuales. `version=latest` usa la última versión del agente; `conversation`, la de la
 * conversación. `pending` si al vencer la espera la extracción sigue corriendo en el fondo. */
export type ReanalyzeVersion = 'conversation' | 'latest';

export function useReanalyze(conversationId: string, extraKeys: readonly (readonly unknown[])[] = []) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (version: ReanalyzeVersion) =>
      unwrap(
        api.POST('/api/v1/calls/{conversation_id}/analyze', {
          params: { path: { conversation_id: conversationId }, query: { version } },
        }),
      ),
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: callKeys.all });
      for (const key of extraKeys) void qc.invalidateQueries({ queryKey: key });
    },
  });
}

// ---- Conversacion por texto (sin llamada) ----

/** `callerPhone` y `workflows` son solo de las pruebas del panel (la API key recibe 403 `panel_test_only`);
 * `variables` son los valores de prueba (y, en una llamada real, los datos de la conversación). */
export function useStartConversation() {
  return useMutation({
    mutationFn: ({
      agentId,
      callerPhone,
      variables,
    }: {
      agentId: string;
      callerPhone?: string;
      variables?: Record<string, string>;
    }) =>
      unwrap(
        api.POST('/api/v1/conversations', {
          body: {
            agent_id: agentId,
            ...(callerPhone ? { caller_phone: callerPhone } : {}),
            ...(variables && Object.keys(variables).length ? { variables } : {}),
            workflows: true,
          },
        }),
      ),
  });
}

export function useSendTurn() {
  return useMutation({
    mutationFn: ({ conversationId, message }: { conversationId: string; message: string }) =>
      unwrap(
        api.POST('/api/v1/conversations/{conversation_id}/turns', {
          params: { path: { conversation_id: conversationId } },
          body: { message },
        }),
      ),
  });
}

// ---- Llamada de prueba por el navegador ----

/** POST /calls sin teléfono (modo prueba) y las credenciales para entrar. Desde el panel de prueba lleva el
 * número simulado, `workflows` y los valores de prueba (`variables`); Inicio no manda ninguno. */
export async function startBrowserCall(
  agentId: string,
  opts: { callerPhone?: string; workflows?: boolean; variables?: Record<string, string> } = {},
) {
  const body: CallIn = { agent_id: agentId };
  if (opts.callerPhone) body.caller_phone = opts.callerPhone;
  if (opts.workflows) body.workflows = true;
  if (opts.variables && Object.keys(opts.variables).length) body.variables = opts.variables;
  const started = await unwrap(api.POST('/api/v1/calls', { body }));
  const creds = await unwrap(
    api.POST('/api/v1/calls/{conversation_id}/join', {
      params: { path: { conversation_id: started.conversation_id } },
    }),
  );
  return { conversationId: started.conversation_id, ...creds };
}

export async function hangUpCall(conversationId: string) {
  await api.POST('/api/v1/calls/{conversation_id}/hangup', {
    params: { path: { conversation_id: conversationId } },
  });
}
