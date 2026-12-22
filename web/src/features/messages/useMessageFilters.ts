import { useSearchParams } from 'react-router';
import { lastDays } from '@/lib/format';
import { fieldParam, readFields, writeFields } from '@/features/calls/analysisFilters';
import type { RangePreset } from '@/features/calls/useCallFilters';
import type { MessageListParams } from './api';

export interface MessageFiltersState {
  client: string | null;
  account: string | null;
  agent: string | null;
  fields: string[];
  direction: string | null;
  type: string | null;
  status: string | null;
  range: RangePreset;
  from: string | null;
  to: string | null;
  page: number;
}

/** Filtros de Mensajes en la URL (se pueden compartir y sobreviven al refresco). */
export function useMessageFilters() {
  const [params, setParams] = useSearchParams();
  const range = (
    ['7', '30', 'custom'].includes(params.get('range') ?? '') ? params.get('range') : '30'
  ) as RangePreset;
  const filters: MessageFiltersState = {
    client: params.get('client'),
    account: params.get('account'),
    agent: params.get('agent'),
    fields: readFields(params),
    direction: params.get('direction'),
    type: params.get('type'),
    status: params.get('status'),
    range,
    from: params.get('from'),
    to: params.get('to'),
    page: Math.max(1, Number(params.get('page')) || 1),
  };

  const update = (patch: Partial<MessageFiltersState>) => {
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
        // Los números son de un cliente.
        if ('client' in patch && !('account' in patch)) next.delete('account');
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

  const apiFilters: Omit<MessageListParams, 'limit' | 'offset'> = {
    client_id: filters.client ?? undefined,
    account_id: filters.account ?? undefined,
    agent_id: filters.agent ?? undefined,
    field: fieldParam(filters.agent, filters.fields),
    direction: (filters.direction as MessageListParams['direction']) ?? undefined,
    type: (filters.type as MessageListParams['type']) ?? undefined,
    status: (filters.status as MessageListParams['status']) ?? undefined,
    date_from: dates.from,
    date_to: dates.to,
  };

  return { filters, update, dates, apiFilters };
}
