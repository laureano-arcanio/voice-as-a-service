import { Card, Group, Select, Stack } from '@mantine/core';
import { PageHeader } from '@/components/PageHeader';
import { useIsAdmin } from '@/features/auth/api';
import { PeriodFilter } from '@/features/calls/CallFiltersBar';
import { PAGE_SIZE } from '@/features/calls/CallsTable';
import { useClients } from '@/features/clients/api';
import { useWaAccounts } from '@/features/whatsapp/api';
import { formatDate } from '@/lib/format';
import { useMessages } from './api';
import { MessagesTable } from './MessagesTable';
import { useMessageFilters } from './useMessageFilters';

/** Chats de WhatsApp y mensajes que envía la plataforma (avisos al equipo, campañas), con los filtros en la URL. */
export function MessagesPage() {
  const isAdmin = useIsAdmin();
  const { filters, update, dates, apiFilters } = useMessageFilters();
  const clients = useClients(isAdmin);
  const accounts = useWaAccounts(filters.client ?? undefined);
  const messages = useMessages({ ...apiFilters, limit: PAGE_SIZE, offset: (filters.page - 1) * PAGE_SIZE });

  return (
    <Stack gap="md">
      <PageHeader
        title="Mensajes"
        description={`Chats y mensajes de WhatsApp del ${formatDate(`${dates.from}T00:00:00`)} al ${formatDate(`${dates.to}T00:00:00`)}`}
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
            label="Número"
            data={[
              { value: '', label: 'Todos' },
              ...(accounts.data ?? []).map((a) => ({ value: a.id, label: a.display_phone_number })),
            ]}
            value={filters.account ?? ''}
            onChange={(v) => update({ account: v || null })}
            allowDeselect={false}
            w={220}
          />
          <PeriodFilter filters={filters} update={update} />
        </Group>
      </Card>
      <MessagesTable
        items={messages.data?.items ?? []}
        total={messages.data?.total ?? 0}
        error={messages.error}
        loading={messages.isPending}
        showClient={isAdmin && !filters.client}
        page={filters.page}
        direction={filters.direction}
        type={filters.type}
        status={filters.status}
        onPage={(page) => update({ page })}
        onDirection={(direction) => update({ direction })}
        onType={(type) => update({ type })}
        onStatus={(status) => update({ status })}
      />
    </Stack>
  );
}
