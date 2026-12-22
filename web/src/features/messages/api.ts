import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import type { components } from '@/api/schema';
import { BROWSER_TZ } from '@/features/calls/api';

export type MessageItem = components['schemas']['MessageItem'];
export type MessageDetail = components['schemas']['MessageDetail'];

export interface MessageListParams {
  client_id?: string;
  account_id?: string;
  agent_id?: string;
  field?: string[];
  direction?: 'in' | 'out';
  type?: 'chat' | 'team_notice' | 'team_relay' | 'template' | 'app' | 'other';
  status?: 'active' | 'closed' | 'sent' | 'delivered' | 'read' | 'failed';
  date_from?: string;
  date_to?: string;
  limit: number;
  offset: number;
}

export const messageKeys = {
  all: ['messages'] as const,
  list: (p: MessageListParams) => ['messages', 'list', p] as const,
  detail: (id: string) => ['messages', 'detail', id] as const,
};

export function useMessages(p: MessageListParams) {
  return useQuery({
    queryKey: messageKeys.list(p),
    queryFn: () => unwrap(api.GET('/api/v1/messages', { params: { query: { ...p, tz: BROWSER_TZ } } })),
    refetchInterval: 5000,
    placeholderData: keepPreviousData,
  });
}

export function useMessage(id: string | undefined) {
  return useQuery({
    queryKey: messageKeys.detail(id ?? ''),
    enabled: !!id,
    queryFn: () =>
      unwrap(api.GET('/api/v1/messages/{message_id}', { params: { path: { message_id: id! } } })),
  });
}
