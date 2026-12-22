import {
  ActionIcon,
  Badge,
  Card,
  Group,
  Pagination,
  Select,
  Table,
  Text,
  Title,
  Tooltip,
} from '@mantine/core';
import { IconArrowDownLeft, IconArrowUpRight, IconTrash } from '@tabler/icons-react';
import { Dash } from '@/components/Badges';
import { confirmAction } from '@/components/confirm';
import { EmptyState, ErrorAlert } from '@/components/QueryState';
import { RowLink } from '@/components/RowLink';
import { useRowLink } from '@/components/useRowLink';
import { useIsAdmin } from '@/features/auth/api';
import { useIsClientAdmin } from '@/features/auth/useIsClientAdmin';
import { useDeleteConversations } from '@/features/calls/api';
import { ReanalyzeButton } from '@/features/calls/ReanalyzeButton';
import { PAGE_SIZE } from '@/features/calls/CallsTable';
import { waErrorText } from '@/features/calls/CallDetailPage';
import { useAreaPath } from '@/features/support/paths';
import { formatDateTime, formatValue } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import { type MessageItem, messageKeys } from './api';
import { STATUS, TYPE, errorText, kindLabel, phoneText } from './labels';

const DIRECTIONS = [
  { value: '', label: 'Todas las direcciones' },
  { value: 'in', label: 'Entrante' },
  { value: 'out', label: 'Saliente' },
];
const TYPES = [
  { value: '', label: 'Todos los tipos' },
  ...Object.entries(TYPE).map(([value, label]) => ({ value, label })),
];
const STATES = [
  { value: '', label: 'Todos los estados' },
  ...['active', 'closed', 'sent', 'delivered', 'read', 'failed'].map((value) => ({
    value,
    label: STATUS[value].label,
  })),
];

/** Flecha de dirección: abajo y verde entrante, arriba y azul saliente. */
export function DirectionIcon({ direction }: { direction: string }) {
  const incoming = direction === 'in';
  const label = incoming ? 'Entrante' : 'Saliente';
  return (
    <Tooltip label={label}>
      <Text
        span
        c={incoming ? 'green' : 'blue'}
        lh={1}
        aria-label={label}
        role="img"
        style={{ display: 'inline-flex' }}
      >
        {incoming ? <IconArrowDownLeft size={18} /> : <IconArrowUpRight size={18} />}
      </Text>
    </Tooltip>
  );
}

/** Estado con su badge; el error de un saliente va en el tooltip. */
export function StatusBadge({ status, error }: { status: string; error?: Record<string, unknown> | null }) {
  const s = STATUS[status] ?? { label: status, color: 'gray' };
  const badge = <Badge color={s.color}>{s.label}</Badge>;
  const text = errorText(error, waErrorText);
  return text ? (
    <Tooltip label={text} multiline maw={320}>
      {badge}
    </Tooltip>
  ) : (
    badge
  );
}

/** Ruta de la fila: el chat abre su conversación; el saliente, su detalle. */
export function messagePath(m: MessageItem): string {
  return m.kind === 'chat' ? `/calls/${m.id}?from=mensajes` : `/mensajes/${m.id}`;
}

export function MessagesTable({
  items,
  total,
  error,
  loading,
  showClient,
  page,
  direction,
  type,
  status,
  onlyChats,
  onPage,
  onDirection,
  onType,
  onStatus,
}: {
  items: MessageItem[];
  total: number;
  error: unknown;
  loading: boolean;
  showClient: boolean;
  page: number;
  direction: string | null;
  type: string | null;
  status: string | null;
  /** Con un agente elegido la lista trae solo chats: lo dice el texto vacío. */
  onlyChats?: boolean;
  onPage: (p: number) => void;
  onDirection: (v: string | null) => void;
  onType: (v: string | null) => void;
  onStatus: (v: string | null) => void;
}) {
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const areaPath = useAreaPath();
  const rowLink = useRowLink();
  const isAdmin = useIsAdmin();
  const isClientAdmin = useIsClientAdmin();
  const showActions = isAdmin || isClientAdmin;
  // Un chat de WhatsApp es una conversación: se borra con su hilo; los salientes no.
  const del = useDeleteConversations([messageKeys.all]);

  const remove = async (id: string) => {
    const ok = await confirmAction({
      title: 'Borrar chat',
      message: 'Se borra el chat con sus mensajes. No se puede deshacer.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (!ok) return;
    del.mutate([id], {
      onSuccess: (r) => notifySuccess(r.deleted === 1 ? 'Chat borrado.' : 'El chat ya no existía.'),
      onError: (e) => notifyError(e),
    });
  };

  return (
    <Card>
      <Group justify="space-between" mb="sm" wrap="wrap">
        <Group gap="xs">
          <Title order={4}>Mensajes</Title>
          <Badge color="gray">{total}</Badge>
        </Group>
        <Group gap="xs">
          <Select
            size="xs"
            data={DIRECTIONS}
            value={direction ?? ''}
            onChange={(v) => onDirection(v || null)}
            allowDeselect={false}
            w={190}
            aria-label="Dirección"
          />
          <Select
            size="xs"
            data={TYPES}
            value={type ?? ''}
            onChange={(v) => onType(v || null)}
            allowDeselect={false}
            w={190}
            aria-label="Tipo"
          />
          <Select
            size="xs"
            data={STATES}
            value={status ?? ''}
            onChange={(v) => onStatus(v || null)}
            allowDeselect={false}
            w={170}
            aria-label="Estado"
          />
        </Group>
      </Group>
      {error ? (
        <ErrorAlert error={error} />
      ) : !loading && items.length === 0 ? (
        <EmptyState>
          {onlyChats
            ? 'Ningún chat de WhatsApp coincide con el agente y los datos elegidos. Con un agente, la lista trae solo chats: los mensajes salientes no tienen agente.'
            : 'Todavía no hay mensajes con estos filtros. Los chats y los mensajes que envía la plataforma por WhatsApp aparecen acá; conectá un número en Canales › WhatsApp.'}
        </EmptyState>
      ) : (
        <Table.ScrollContainer minWidth={900 + (showClient ? 130 : 0) + (showActions ? 90 : 0)}>
          <Table highlightOnHover style={{ whiteSpace: 'nowrap' }}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Fecha</Table.Th>
                {showClient && <Table.Th>Cliente</Table.Th>}
                <Table.Th>Dirección</Table.Th>
                <Table.Th>Tipo</Table.Th>
                <Table.Th>Contacto</Table.Th>
                <Table.Th>Número</Table.Th>
                <Table.Th>Línea</Table.Th>
                <Table.Th>Estado</Table.Th>
                {showActions && <Table.Th className="row-actions" />}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {items.map((m) => (
                <Table.Tr key={`${m.kind}-${m.id}`} {...rowLink(areaPath(messagePath(m)))}>
                  <Table.Td>
                    <RowLink
                      to={areaPath(messagePath(m))}
                      label={`Ver ${m.kind === 'chat' ? 'chat' : 'mensaje'} del ${formatDateTime(m.created_at)}`}
                    >
                      {formatDateTime(m.created_at)}
                    </RowLink>
                  </Table.Td>
                  {showClient && <Table.Td>{formatValue(m.client_name) || <Dash />}</Table.Td>}
                  <Table.Td>
                    <DirectionIcon direction={m.direction} />
                  </Table.Td>
                  <Table.Td>{kindLabel(m)}</Table.Td>
                  <Table.Td>{formatValue(m.name) || <Dash />}</Table.Td>
                  <Table.Td>
                    {m.wa_id ? (
                      <Text span className="mono">
                        {phoneText(m.wa_id)}
                      </Text>
                    ) : (
                      <Dash />
                    )}
                  </Table.Td>
                  <Table.Td>
                    {m.business_number ? (
                      <Text span className="mono">
                        {m.business_number}
                      </Text>
                    ) : (
                      <Dash />
                    )}
                  </Table.Td>
                  <Table.Td>
                    <StatusBadge status={m.status} error={m.error} />
                  </Table.Td>
                  {showActions && (
                    <Table.Td ta="right" className="row-actions" onClick={(e) => e.stopPropagation()}>
                      <Group gap={4} justify="flex-end" wrap="nowrap">
                        {m.kind === 'chat' && m.status !== 'active' && (
                          <ReanalyzeButton
                            conversationId={m.id}
                            agentVersion={m.agent_version}
                            hasAnalysis={m.has_analysis}
                            callStatus={m.status}
                            analysisStatus={m.analysis_status}
                            extraKeys={[messageKeys.all]}
                            compact
                          />
                        )}
                        {isAdmin && m.kind === 'chat' && (
                          <Tooltip label={m.status === 'active' ? 'El chat está en curso' : 'Borrar chat'}>
                            <ActionIcon
                              variant="subtle"
                              color="red"
                              disabled={m.status === 'active'}
                              loading={del.isPending && del.variables?.includes(m.id)}
                              onClick={() => void remove(m.id)}
                              aria-label="Borrar chat"
                            >
                              <IconTrash size={16} />
                            </ActionIcon>
                          </Tooltip>
                        )}
                      </Group>
                    </Table.Td>
                  )}
                </Table.Tr>
              ))}
            </Table.Tbody>
          </Table>
        </Table.ScrollContainer>
      )}
      {pages > 1 && (
        <Group justify="flex-end" mt="sm">
          <Pagination total={pages} value={Math.min(page, pages)} onChange={onPage} size="sm" />
        </Group>
      )}
    </Card>
  );
}
