import { useSearchParams } from 'react-router';
import { lastDays } from '@/lib/format';
import type { RangePreset } from '@/features/calls/useCallFilters';
import { fieldParam, readFields, writeFields } from '@/features/calls/analysisFilters';
import type { WebChatListParams, WebChatStatus } from './api';

export interface WebChatFiltersState {
  client: string | null;
  agent: string | null;
  status: string | null;
  fields: string[];
  range: RangePreset;
  from: string | null;
  to: string | null;
  page: number;
}

const STATUSES: WebChatStatus[] = ['active', 'idle', 'closed'];

/** Filtros de Chat web en la URL (se pueden compartir y sobreviven al refresco). */
export function useWebChatFilters() {
  const [params, setParams] = useSearchParams();
  const range = (
    ['7', '30', 'custom'].includes(params.get('range') ?? '') ? params.get('range') : '30'
  ) as RangePreset;
  const rawStatus = params.get('status');
  const status = STATUSES.includes(rawStatus as WebChatStatus) ? rawStatus : null;
  const filters: WebChatFiltersState = {
    client: params.get('client'),
    agent: params.get('agent'),
    status,
    fields: readFields(params),
    range,
    from: params.get('from'),
    to: params.get('to'),
    page: Math.max(1, Number(params.get('page')) || 1),
  };

  const update = (patch: Partial<WebChatFiltersState>) => {
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const [k, v] of Object.entries(patch)) {
          if (k === 'fields') writeFields(next, v as string[]);
          else if (v == null || v === '' || (k === 'range' && v === '30') || (k === 'page' && v === 1))
            next.delete(k);
          else next.set(k, String(v));
        }
        // Los datos del análisis son de un agente: al cambiar de agente o de cliente, se borran.
        if (('agent' in patch || 'client' in patch) && !('fields' in patch)) next.delete('f');
        // Los agentes son de un cliente: al cambiar de cliente, el filtro de agente se borra.
        if ('client' in patch && !('agent' in patch)) next.delete('agent');
        if (!('page' in patch)) next.delete('page');
        return next;
      },
      { replace: true },
    );
  };

  const dates =
    range === 'custom'
      ? filters.from && filters.to
        ? { from: filters.from, to: filters.to }
        : lastDays(30)
      : lastDays(Number(range));

  const apiFilters: Omit<WebChatListParams, 'limit' | 'offset'> = {
    client_id: filters.client ?? undefined,
    agent_id: filters.agent ?? undefined,
    status: (filters.status as WebChatStatus | null) ?? undefined,
    field: fieldParam(filters.agent, filters.fields),
    date_from: dates.from,
    date_to: dates.to,
  };

  return { filters, update, dates, apiFilters };
}
