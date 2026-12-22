import { Card, Group, Select, Stack } from '@mantine/core';
import { Link } from 'react-router';
import { PageHeader } from '@/components/PageHeader';
import { useAgents } from '@/features/agents/api';
import { useIsAdmin } from '@/features/auth/api';
import { AnalysisFieldFilters } from '@/features/calls/AnalysisFieldFilters';
import { PeriodFilter } from '@/features/calls/CallFiltersBar';
import { PAGE_SIZE } from '@/features/calls/CallsTable';
import { useClients } from '@/features/clients/api';
import { useAreaPath } from '@/features/support/paths';
import { formatDate } from '@/lib/format';
import { useWebChats } from './api';
import { WEB_CHAT_STATUS } from './labels';
import { WebChatsTable } from './WebChatsTable';
import { useWebChatFilters } from './useWebChatFilters';

const STATUSES = [
  { value: '', label: 'Todos los estados' },
  ...Object.entries(WEB_CHAT_STATUS).map(([value, s]) => ({ value, label: s.label })),
];

/** Conversaciones del chat web embebible (docs/features/CHAT_WEB.md), con los filtros en la URL. */
export function WebChatsPage() {
  const isAdmin = useIsAdmin();
  const areaPath = useAreaPath();
  const { filters, update, dates, apiFilters } = useWebChatFilters();
  const clients = useClients(isAdmin);
  const agents = useAgents(filters.client ?? undefined, true);
  const chats = useWebChats({ ...apiFilters, limit: PAGE_SIZE, offset: (filters.page - 1) * PAGE_SIZE });

  return (
    <Stack gap="md">
      <PageHeader
        title="Chat web"
        description={`Conversaciones del chat embebible del ${formatDate(`${dates.from}T00:00:00`)} al ${formatDate(`${dates.to}T00:00:00`)}`}
      />
      <Card>
        <Group gap="sm" align="flex-end" wrap="wrap">
          {isAdmin && (
            <Select
              label="Cliente"
              data={[
                { value: '', label: 'Todos' },
                ...(clients.data ?? []).map((c) => ({ value: c.id, label: c.name })),
              ]}
              value={filters.client ?? ''}
              onChange={(v) => update({ client: v || null })}
              allowDeselect={false}
              searchable
              w={200}
            />
          )}
          <Select
            label="Agente"
            data={[
              { value: '', label: 'Todos' },
              ...(agents.data ?? []).map((a) => ({ value: a.id, label: a.name })),
            ]}
            value={filters.agent ?? ''}
            onChange={(v) => update({ agent: v || null })}
            allowDeselect={false}
            searchable
            w={220}
          />
          <Select
            label="Estado"
            data={STATUSES}
            value={filters.status ?? ''}
            onChange={(v) => update({ status: (v || null) as typeof filters.status })}
            allowDeselect={false}
            w={180}
          />
          <PeriodFilter filters={filters} update={update} />
        </Group>
        <AnalysisFieldFilters
          key={filters.agent ?? ''}
          agentId={filters.agent}
          fields={filters.fields}
          onChange={(fields) => update({ fields })}
        />
      </Card>
      <WebChatsTable
        items={chats.data?.items ?? []}
        total={chats.data?.total ?? 0}
        error={chats.error}
        loading={chats.isPending}
        showClient={isAdmin && !filters.client}
        page={filters.page}
        onPage={(page) => update({ page })}
        empty={
          <>
            Todavía no hay conversaciones del chat web con estos filtros. Creá el chat de un agente en{' '}
            <Link to={areaPath('/agents')}>Mis agentes</Link> y pegá la burbuja en tu sitio.
          </>
        }
      />
    </Stack>
  );
}
