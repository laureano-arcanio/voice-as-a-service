import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import type { components } from '@/api/schema';

type S = components['schemas'];

/** Catalogo de inferencia de Atentina (Administración > Modelos, docs/features/LLM_CONEXIONES.md). Las keys
 * nunca vuelven: solo `last4` y `has_key`/`has_own_key`. */
export type InferenceServer = S['InferenceServerOut'];
export type InferenceServerIn = S['InferenceServerIn'];
export type InferenceServerPatch = S['InferenceServerPatch'];
export type InferenceServerTest = S['InferenceServerTestOut'];
export type InferenceModel = S['InferenceCatalogModelOut'];
export type InferenceModelIn = S['InferenceCatalogModelIn'];
export type InferenceModelPatch = S['InferenceCatalogModelPatch'];
export type InferenceReindexPreview = S['InferenceReindexPreviewOut'];
export type ServerClient = S['InferenceServerClientOut'];
export type Reasoning = InferenceModel['reasoning'];
export type ServerKind = InferenceServer['kind'];
export type ModelTask = InferenceModel['task'];

const SERVERS = '/api/v1/admin/llm-servers';
const MODELS = '/api/v1/admin/llm-models';

export const adminLlmKeys = {
  servers: ['admin-llm-servers'] as const,
  models: ['admin-llm-models'] as const,
  clients: (serverId: string) => ['admin-llm-server-clients', serverId] as const,
};

export function useInferenceServers() {
  return useQuery({
    queryKey: adminLlmKeys.servers,
    queryFn: () => unwrap(api.GET(SERVERS)),
  });
}

export function useCreateInferenceServer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: InferenceServerIn) => unwrap(api.POST(SERVERS, { body })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminLlmKeys.servers }),
  });
}

export function useUpdateInferenceServer() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: InferenceServerPatch }) =>
      unwrap(api.PATCH(`${SERVERS}/{server_id}`, { params: { path: { server_id: id } }, body })),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: adminLlmKeys.servers });
      // Cambiar la URL o la key vuelve a pendiente la prueba de sus modelos.
      void qc.invalidateQueries({ queryKey: adminLlmKeys.models });
    },
  });
}

/** Lee los modelos que sirve el servidor (no guarda nada). La lista se usa para elegir el modelo de un alta. */
export function useTestInferenceServer() {
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.POST(`${SERVERS}/{server_id}/test`, { params: { path: { server_id: id } } })),
  });
}

export function useInferenceModels(poll = false) {
  return useQuery({
    queryKey: adminLlmKeys.models,
    queryFn: () => unwrap(api.GET(MODELS)),
    // Avance del reindexado del default de embeddings: refresca cada 5 s mientras falte.
    refetchInterval: poll
      ? (q) =>
          q.state.data?.some(
            (m) => m.task === 'embedding' && m.is_default && m.index && m.index.done < m.index.total,
          )
            ? 5_000
            : false
      : false,
  });
}

export function useCreateInferenceModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (body: InferenceModelIn) => unwrap(api.POST(MODELS, { body })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminLlmKeys.models }),
  });
}

export function useUpdateInferenceModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, body }: { id: string; body: InferenceModelPatch }) =>
      unwrap(api.PATCH(`${MODELS}/{model_id}`, { params: { path: { model_id: id } }, body })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminLlmKeys.models }),
  });
}

/** Lo que se recalcula si el modelo `model` queda en el default de embeddings `id` (filas, tokens y costo). */
export function useReindexPreview() {
  return useMutation({
    mutationFn: ({ id, model }: { id: string; model: string }) =>
      unwrap(
        api.GET(`${MODELS}/{model_id}/reindex-preview`, {
          params: { path: { model_id: id }, query: { model } },
        }),
      ),
  });
}

/** La prueba de salida JSON guiada (la de las BYOK) con este modelo; guarda el resultado. */
export function useTestInferenceModel() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) =>
      unwrap(api.POST(`${MODELS}/{model_id}/test`, { params: { path: { model_id: id } } })),
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminLlmKeys.models }),
  });
}

export function useServerClients(serverId: string | null) {
  return useQuery({
    queryKey: adminLlmKeys.clients(serverId ?? ''),
    queryFn: () =>
      unwrap(api.GET(`${SERVERS}/{server_id}/clients`, { params: { path: { server_id: serverId! } } })),
    enabled: !!serverId,
  });
}

/** Habilita al cliente con su key o, sin ella, con la global del servidor. Rotar la key es otro PUT. */
export function usePutServerClient(serverId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ clientId, apiKey }: { clientId: string; apiKey?: string }) =>
      unwrap(
        api.PUT(`${SERVERS}/{server_id}/clients/{client_id}`, {
          params: { path: { server_id: serverId, client_id: clientId } },
          body: { api_key: apiKey?.trim() || null },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminLlmKeys.clients(serverId) }),
  });
}

export function useDeleteServerClient(serverId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (clientId: string) =>
      unwrap(
        api.DELETE(`${SERVERS}/{server_id}/clients/{client_id}`, {
          params: { path: { server_id: serverId, client_id: clientId } },
        }),
      ),
    onSuccess: () => void qc.invalidateQueries({ queryKey: adminLlmKeys.clients(serverId) }),
  });
}
