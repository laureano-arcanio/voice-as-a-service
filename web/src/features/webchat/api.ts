import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import type { components } from '@/api/schema';
import { BROWSER_TZ, useDeleteConversations } from '@/features/calls/api';

export type WebChatItem = components['schemas']['WebChatItem'];
export type WebChatDetail = components['schemas']['WebChatDetail'];
export type WebChatStatus = WebChatItem['status'];

export interface WebChatListParams {
  client_id?: string;
  agent_id?: string;
  status?: WebChatStatus;
  field?: string[];
  date_from?: string;
  date_to?: string;
  limit: number;
  offset: number;
}

export const webChatKeys = {
  all: ['web-chats'] as const,
  list: (p: WebChatListParams) => ['web-chats', 'list', p] as const,
  detail: (id: string) => ['web-chats', 'detail', id] as const,
};

/** Borrar un chat web (solo admin): además de las conversaciones, refresca la lista y el detalle. */
export function useDeleteWebChats() {
  return useDeleteConversations([webChatKeys.all]);
}

/** Chat web (docs/features/CHAT_WEB.md): las conversaciones del chat embebible, de la más nueva a la más vieja. */
export function useWebChats(p: WebChatListParams) {
  return useQuery({
    queryKey: webChatKeys.list(p),
    queryFn: () => unwrap(api.GET('/api/v1/web-chats', { params: { query: { ...p, tz: BROWSER_TZ } } })),
    refetchInterval: 5000,
    placeholderData: keepPreviousData,
  });
}

/** Un chat web con su transcripción; se refresca cada 5 s mientras está en curso. */
export function useWebChat(id: string | undefined) {
  return useQuery({
    queryKey: webChatKeys.detail(id ?? ''),
    enabled: !!id,
    queryFn: () =>
      unwrap(api.GET('/api/v1/web-chats/{conversation_id}', { params: { path: { conversation_id: id! } } })),
    refetchInterval: (query) => (query.state.data?.status === 'active' ? 5000 : false),
  });
}
