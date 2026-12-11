import { ActionIcon, Badge, Card, Group, Pagination, Table, Title, Tooltip } from '@mantine/core';
import { IconTrash } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import { Dash } from '@/components/Badges';
import { confirmAction } from '@/components/confirm';
import { EmptyState, ErrorAlert } from '@/components/QueryState';
import { RowLink } from '@/components/RowLink';
import { useRowLink } from '@/components/useRowLink';
import { useIsAdmin } from '@/features/auth/api';
import { useIsClientAdmin } from '@/features/auth/useIsClientAdmin';
import { PAGE_SIZE } from '@/features/calls/CallsTable';
import { ReanalyzeButton } from '@/features/calls/ReanalyzeButton';
import { useAreaPath } from '@/features/support/paths';
import { formatDateTime, formatDuration, formatValue } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import { useDeleteWebChats, type WebChatItem, webChatKeys } from './api';
import { CONVERSION, WEB_CHAT_STATUS } from './labels';

export type WebChatRow = WebChatItem;

/** Estado del chat con su badge. */
export function WebChatStatusBadge({ status }: { status: WebChatItem['status'] }) {
  const s = WEB_CHAT_STATUS[status];
  return <Badge color={s.color}>{s.label}</Badge>;
}

/** Cuántos datos tomó el agente. */
export function ConversionBadge({ conversion }: { conversion: string | null }) {
  if (!conversion) return <Dash />;
  const c = CONVERSION[conversion] ?? { label: conversion, color: 'gray' };
  return <Badge color={c.color} variant="light">{c.label}</Badge>;
}

/** Lista paginada de conversaciones del chat web. La fila abre su detalle. */
export function WebChatsTable({
  items,
  total,
  error,
  loading,
  showClient,
  page,
  onPage,
  empty,
}: {
  items: WebChatItem[];
  total: number;
  error: unknown;
  loading: boolean;
  showClient: boolean;
  page: number;
  onPage: (p: number) => void;
  empty: ReactNode;
}) {
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const areaPath = useAreaPath();
  const rowLink = useRowLink();
  const isAdmin = useIsAdmin();
  const isClientAdmin = useIsClientAdmin();
  // Borrar es del admin de la plataforma; volver a correr el análisis, del Admin del cliente.
  const showActions = isAdmin || isClientAdmin;
  const del = useDeleteWebChats();
  const path = (id: string) => areaPath(`/chat-web/${id}`);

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
          <Title order={4}>Chat web</Title>
          <Badge color="gray">{total}</Badge>
        </Group>
      </Group>
      {error ? (
        <ErrorAlert error={error} />
      ) : !loading && items.length === 0 ? (
        <EmptyState>{empty}</EmptyState>
      ) : (
        <Table.ScrollContainer minWidth={860 + (showClient ? 130 : 0) + (showActions ? 90 : 0)}>
          <Table highlightOnHover style={{ whiteSpace: 'nowrap' }}>
            <Table.Thead>
              <Table.Tr>
                <Table.Th>Inicio</Table.Th>
                {showClient && <Table.Th>Cliente</Table.Th>}
                <Table.Th>Agente</Table.Th>
                <Table.Th>Sitio</Table.Th>
                <Table.Th>Turnos</Table.Th>
                <Table.Th>Duración</Table.Th>
                <Table.Th>Estado</Table.Th>
                <Table.Th>Datos</Table.Th>
                {showActions && <Table.Th className="row-actions" />}
              </Table.Tr>
            </Table.Thead>
            <Table.Tbody>
              {items.map((c) => (
                <Table.Tr key={c.id} {...rowLink(path(c.id))}>
                  <Table.Td>
                    <RowLink to={path(c.id)} label={`Ver el chat web del ${formatDateTime(c.started_at)}`}>
                      {formatDateTime(c.started_at)}
                    </RowLink>
                  </Table.Td>
                  {showClient && <Table.Td>{formatValue(c.client_name) || <Dash />}</Table.Td>}
                  <Table.Td>{formatValue(c.agent_name) || <Dash />}</Table.Td>
                  <Table.Td>
                    {c.site_host ? <Tooltip label={c.site_host}><span>{c.site_host}</span></Tooltip> : <Dash />}
                  </Table.Td>
                  <Table.Td>{c.turns}</Table.Td>
                  <Table.Td>
                    <span className="mono">{formatDuration(c.duration_seconds)}</span>
                  </Table.Td>
                  <Table.Td>
                    <WebChatStatusBadge status={c.status} />
                  </Table.Td>
                  <Table.Td>
                    <ConversionBadge conversion={c.conversion} />
                  </Table.Td>
                  {showActions && (
                    <Table.Td ta="right" className="row-actions" onClick={(e) => e.stopPropagation()}>
                      <Group gap={4} justify="flex-end" wrap="nowrap">
                        {c.status !== 'active' && (
                          <ReanalyzeButton
                            conversationId={c.id}
                            agentVersion={null}
                            hasAnalysis={c.has_analysis}
                            callStatus={c.status}
                            analysisStatus={c.analysis_status}
                            extraKeys={[webChatKeys.all]}
                            compact
                          />
                        )}
                        {isAdmin && (
                          <Tooltip label={c.status === 'active' ? 'El chat está en curso' : 'Borrar chat'}>
                            <ActionIcon
                              variant="subtle"
                              color="red"
                              disabled={c.status === 'active'}
                              loading={del.isPending && del.variables?.includes(c.id)}
                              onClick={() => void remove(c.id)}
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
