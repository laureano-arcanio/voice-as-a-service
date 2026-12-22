import { useSearchParams } from 'react-router';
import { lastDays } from '@/lib/format';
import type { CallFilters } from '@/features/calls/api';
import { fieldParam, readFields, writeFields } from './analysisFilters';

export type RangePreset = '7' | '30' | 'custom';
export type AnsweredFilter = 'agent' | 'team';

export interface CallFiltersState {
  client: string | null;
  agent: string | null;
  campaign: string | null;
  range: RangePreset;
  from: string | null;
  to: string | null;
  status: string | null;
  mode: string | null;
  /** Quién atendió las entrantes: `agent` o `team`. */
  answered: AnsweredFilter | null;
  /** Usuario del panel que llamó o atendió (llamadas directas). */
  user: string | null;
  /** Datos del análisis (`f` en la URL): `nombre:operador[:valor]`; con un agente elegido. */
  fields: string[];
  /** Solapa de la administración (ConversationsPage). */
  tab: string | null;
  page: number;
}

/** Filtros de las conversaciones en la URL (se pueden compartir y sobreviven al refresco). */
export function useCallFilters() {
  const [params, setParams] = useSearchParams();
  const range = (
    ['7', '30', 'custom'].includes(params.get('range') ?? '') ? params.get('range') : '30'
  ) as RangePreset;
  const filters: CallFiltersState = {
    client: params.get('client'),
    agent: params.get('agent'),
    campaign: params.get('campaign'),
    range,
    from: params.get('from'),
    to: params.get('to'),
    status: params.get('status'),
    mode: params.get('mode'),
    answered: ['agent', 'team'].includes(params.get('answered') ?? '')
      ? (params.get('answered') as AnsweredFilter)
      : null,
    user: params.get('user'),
    fields: readFields(params),
    tab: params.get('tab'),
    page: Math.max(1, Number(params.get('page')) || 1),
  };

  const update = (patch: Partial<CallFiltersState>) => {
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
        // Los usuarios son de un cliente: al cambiar de cliente, el filtro de usuario se borra.
        if ('client' in patch && !('user' in patch)) next.delete('user');
        // Cambiar un filtro vuelve a la primera pagina.
        if (!('page' in patch)) next.delete('page');
        return next;
      },
      { replace: true },
    );
  };

  // Rango efectivo: los presets son relativos a hoy; el personalizado necesita las dos fechas.
  const dates =
    range === 'custom'
      ? filters.from && filters.to
        ? { from: filters.from, to: filters.to }
        : lastDays(30)
      : lastDays(Number(range));

  const apiFilters: CallFilters = {
    client_id: filters.client ?? undefined,
    agent_id: filters.agent ?? undefined,
    campaign_id: filters.campaign ?? undefined,
    field: fieldParam(filters.agent, filters.fields),
    date_from: dates.from,
    date_to: dates.to,
  };

  return { filters, update, dates, apiFilters };
}
