import { Badge, Card, Group, Table, Text } from '@mantine/core';
import { Dash, LiveBadge } from '@/components/Badges';
import { EmptyState } from '@/components/QueryState';
import { RowLink } from '@/components/RowLink';
import { useRowLink } from '@/components/useRowLink';
import { formatDateTime } from '@/lib/format';
import { isActive, runOverview, runStatusLabel, type TestRun } from './api';
import { VariantLines } from './RunOverview';

/** Estado de la fila: corriendo con su avance; el resto, la etiqueta de `RunStatus`. */
function StateCell({ run }: { run: TestRun }) {
  const { label, color } = runStatusLabel(run);
  if (isActive(run.status) && !run.cancel_requested_at)
    return (
      <Group gap="xs" wrap="nowrap">
        <LiveBadge>{label}</LiveBadge>
        <Text size="xs" c="dimmed">
          {run.done}/{run.total}
        </Text>
      </Group>
    );
  return <Badge color={color}>{label}</Badge>;
}

/** Las corridas del agente, la más nueva primero; la fila entera abre el detalle (`detailPath`). */
export function RunsList({ runs, detailPath }: { runs: TestRun[]; detailPath: (id: string) => string }) {
  const rowLink = useRowLink();
  if (!runs.length) return <EmptyState>Todavía no se corrió ninguna prueba.</EmptyState>;
  return (
    <Card withBorder p={0}>
      <Table.ScrollContainer minWidth={640}>
        <Table highlightOnHover>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Fecha</Table.Th>
              <Table.Th>Estado</Table.Th>
              <Table.Th>Casos</Table.Th>
              <Table.Th>Resultado</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {runs.map((run) => (
              <Table.Tr key={run.id} {...rowLink(detailPath(run.id))}>
                <Table.Td>
                  <RowLink to={detailPath(run.id)} label={`Ver la corrida del ${formatDateTime(run.created_at)}`}>
                    {formatDateTime(run.created_at)}
                  </RowLink>
                </Table.Td>
                <Table.Td>
                  <StateCell run={run} />
                </Table.Td>
                <Table.Td>
                  <Text size="sm">
                    {run.cases?.length ? `${run.cases.length} × ${run.repetitions}` : <Dash />}
                  </Text>
                </Table.Td>
                <Table.Td>
                  <VariantLines overview={runOverview(run)} />
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Card>
  );
}
