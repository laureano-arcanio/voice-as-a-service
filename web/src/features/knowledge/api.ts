import { keepPreviousData, useMutation, useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import type { components } from '@/api/schema';
import { useMe } from '@/features/auth/api';

export type KnowledgeBase = components['schemas']['KnowledgeBaseOut'];
export type KnowledgeBaseIn = components['schemas']['KnowledgeBaseIn'];
export type KnowledgeEntry = components['schemas']['KnowledgeEntryOut'];
export type KnowledgeEntryPage = components['schemas']['KnowledgeEntryPage'];
export type KnowledgeImportOut = components['schemas']['KnowledgeImportOut'];
export type KnowledgeGap = components['schemas']['KnowledgeGapOut'];
export type KnowledgeGapPage = components['schemas']['KnowledgeGapPage'];
export type KnowledgeSearchOut = components['schemas']['KnowledgeSearchOut'];
export type KnowledgeSearchIn = components['schemas']['KnowledgeSearchIn'];
export type KnowledgeMedia = components['schemas']['KnowledgeMediaOut'];
export type KnowledgeMediaUpdate = components['schemas']['KnowledgeMediaUpdate'];
export type KnowledgeGapStatus = 'pending' | 'answered' | 'dismissed' | 'all';

/** Página de la tabla de entradas (API: hasta 100). */
export const ENTRIES_PAGE = 50;

/** Bases de conocimiento del cliente (docs/features/CONOCIMIENTO.md). */
export const knowledgeKeys = {
  all: ['knowledge'] as const,
  bases: (clientId: string) => ['knowledge', 'bases', clientId] as const,
  entries: (clientId: string, slug: string, q: string, offset: number) =>
    ['knowledge', 'entries', clientId, slug, q, offset] as const,
  allEntries: (clientId: string, slug: string) =>
    ['knowledge', 'all-entries', clientId, slug] as const,
  media: (clientId: string, slug: string, entryId: string) =>
    ['knowledge', 'media', clientId, slug, entryId] as const,
  gaps: (clientId: string, status: KnowledgeGapStatus) =>
    ['knowledge', 'gaps', clientId, status] as const,
};

/** Ruta del archivo de un medio de la base para el panel (la cookie de sesión viaja sola). */
export function knowledgeMediaFileUrl(clientId: string, mediaId: string): string {
  return `/api/v1/clients/${encodeURIComponent(clientId)}/knowledge-media/${encodeURIComponent(mediaId)}/file`;
}

/** Las bases de conocimiento del cliente (GET /clients/{client_id}/knowledge-bases). */
export function useKnowledgeBases(clientId: string | undefined) {
  return useQuery({
    queryKey: knowledgeKeys.bases(clientId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/clients/{client_id}/knowledge-bases', {
          params: { path: { client_id: clientId! } },
        }),
      ),
    enabled: !!clientId,
  });
}

/** Invalida bases, entradas y huecos: un cambio de entradas sube la revisión y mueve el contador. */
function useInvalidateKnowledge() {
  const qc = useQueryClient();
  return () => void qc.invalidateQueries({ queryKey: knowledgeKeys.all });
}

export function useCreateKnowledgeBase(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (body: KnowledgeBaseIn) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-bases', {
          params: { path: { client_id: clientId! } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useDeleteKnowledgeBase(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (slug: string) =>
      unwrap(
        api.DELETE('/api/v1/clients/{client_id}/knowledge-bases/{slug}', {
          params: { path: { client_id: clientId!, slug } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useKnowledgeEntries(
  clientId: string | undefined,
  slug: string | undefined,
  q: string,
  offset: number,
) {
  return useQuery({
    queryKey: knowledgeKeys.entries(clientId ?? '', slug ?? '', q, offset),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries', {
          params: {
            path: { client_id: clientId!, slug: slug! },
            query: { q: q || undefined, offset, limit: ENTRIES_PAGE },
          },
        }),
      ),
    enabled: !!clientId && !!slug,
    placeholderData: keepPreviousData,
  });
}

/** Todas las entradas de las bases (para elegir una al fusionar un hueco): pagina hasta el total. */
async function fetchAllEntries(clientId: string, slug: string): Promise<KnowledgeEntry[]> {
  const first = await unwrap(
    api.GET('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries', {
      params: { path: { client_id: clientId, slug }, query: { offset: 0, limit: 100 } },
    }),
  );
  let items = first.items;
  while (items.length < first.total) {
    const next = await unwrap(
      api.GET('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries', {
        params: { path: { client_id: clientId, slug }, query: { offset: items.length, limit: 100 } },
      }),
    );
    if (!next.items.length) break;
    items = [...items, ...next.items];
  }
  return items;
}

export function useEntriesByBases(
  clientId: string | undefined,
  slugs: string[],
  enabled = true,
) {
  const queries = useQueries({
    queries: slugs.map((slug) => ({
      queryKey: knowledgeKeys.allEntries(clientId ?? '', slug),
      queryFn: () => fetchAllEntries(clientId!, slug),
      enabled: enabled && !!clientId,
    })),
  });
  return {
    entries: queries.flatMap((q) => q.data ?? []),
    isPending: queries.some((q) => q.isPending),
    isError: queries.some((q) => q.isError),
    refetch: () => queries.forEach((q) => void q.refetch()),
  };
}

export function useCreateKnowledgeEntry(clientId: string | undefined, slug: string) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (body: { title: string; content: string }) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries', {
          params: { path: { client_id: clientId!, slug } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useUpdateKnowledgeEntry(clientId: string | undefined, slug: string) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: ({
      entryId,
      body,
    }: {
      entryId: string;
      body: { title?: string; content?: string; enabled?: boolean };
    }) =>
      unwrap(
        api.PATCH('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}', {
          params: { path: { client_id: clientId!, slug, entry_id: entryId } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useDeleteKnowledgeEntry(clientId: string | undefined, slug: string) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (entryId: string) =>
      unwrap(
        api.DELETE('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}', {
          params: { path: { client_id: clientId!, slug, entry_id: entryId } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useImportKnowledgeEntries(clientId: string | undefined, slug: string) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (body: { csv: string }) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries/import', {
          params: { path: { client_id: clientId!, slug } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useSearchKnowledge(clientId: string | undefined) {
  return useMutation({
    mutationFn: (body: KnowledgeSearchIn) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge/search', {
          params: { path: { client_id: clientId! } },
          body,
        }),
      ),
  });
}

/** Las fotos y videos de una entrada (docs/features/CONOCIMIENTO.md, Medios). */
export function useKnowledgeMedia(clientId: string | undefined, slug: string, entryId: string | null) {
  return useQuery({
    queryKey: knowledgeKeys.media(clientId ?? '', slug, entryId ?? ''),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}/media', {
          params: { path: { client_id: clientId!, slug, entry_id: entryId! } },
        }),
      ),
    enabled: !!clientId && !!slug && !!entryId,
  });
}

export function useUploadKnowledgeMedia(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: ({
      slug,
      entryId,
      file,
      description,
    }: {
      slug: string;
      entryId: string;
      file: File;
      description: string;
    }) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-bases/{slug}/entries/{entry_id}/media', {
          params: { path: { client_id: clientId!, slug, entry_id: entryId } },
          body: { file: file as unknown as string, description },
          bodySerializer: (body) => {
            const form = new FormData();
            form.append('file', (body as unknown as { file: File }).file);
            form.append('description', (body as unknown as { description: string }).description);
            return form;
          },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useUpdateKnowledgeMedia(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: ({ mediaId, body }: { mediaId: string; body: KnowledgeMediaUpdate }) =>
      unwrap(
        api.PATCH('/api/v1/clients/{client_id}/knowledge-media/{media_id}', {
          params: { path: { client_id: clientId!, media_id: mediaId } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

/** Reordena los medios: manda `position` 0..n-1 solo de los que cambian y recarga una vez. */
export function useMoveKnowledgeMedia(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: async (order: KnowledgeMedia[]) => {
      for (let i = 0; i < order.length; i += 1) {
        const m = order[i]!;
        if (m.position !== i) {
          await unwrap(
            api.PATCH('/api/v1/clients/{client_id}/knowledge-media/{media_id}', {
              params: { path: { client_id: clientId!, media_id: m.id } },
              body: { position: i },
            }),
          );
        }
      }
    },
    onSuccess: invalidate,
  });
}

export function useDeleteKnowledgeMedia(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (mediaId: string) =>
      unwrap(
        api.DELETE('/api/v1/clients/{client_id}/knowledge-media/{media_id}', {
          params: { path: { client_id: clientId!, media_id: mediaId } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useKnowledgeGaps(
  clientId: string | undefined,
  status: KnowledgeGapStatus = 'pending',
  enabled = true,
) {
  return useQuery({
    queryKey: knowledgeKeys.gaps(clientId ?? '', status),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/clients/{client_id}/knowledge-gaps', {
          params: { path: { client_id: clientId! }, query: { status } },
        }),
      ),
    enabled: enabled && !!clientId,
  });
}

/** Contador de huecos pendientes (menú e Inicio), solo si el plan incluye la función. */
export function useKnowledgePendingCount(enabled = true) {
  const { data: me } = useMe();
  const clientId = me?.client_id ?? undefined;
  return useQuery({
    queryKey: knowledgeKeys.gaps(clientId ?? '', 'pending'),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/clients/{client_id}/knowledge-gaps', {
          params: { path: { client_id: clientId! }, query: { status: 'pending' } },
        }),
      ),
    enabled: enabled && !!clientId,
    select: (page) => page.pending,
  });
}

export function useAnswerKnowledgeGap(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: ({
      gapId,
      body,
    }: {
      gapId: string;
      body: { base: string; title?: string; content?: string };
    }) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-gaps/{gap_id}/answer', {
          params: { path: { client_id: clientId!, gap_id: gapId } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useMergeKnowledgeGap(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: ({
      gapId,
      body,
    }: {
      gapId: string;
      body: { entry_id: string; content?: string };
    }) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-gaps/{gap_id}/merge', {
          params: { path: { client_id: clientId!, gap_id: gapId } },
          body,
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useDismissKnowledgeGap(clientId: string | undefined) {
  const invalidate = useInvalidateKnowledge();
  return useMutation({
    mutationFn: (gapId: string) =>
      unwrap(
        api.POST('/api/v1/clients/{client_id}/knowledge-gaps/{gap_id}/dismiss', {
          params: { path: { client_id: clientId!, gap_id: gapId } },
        }),
      ),
    onSuccess: invalidate,
  });
}
