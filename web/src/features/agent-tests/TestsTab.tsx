import { Alert, Badge, Button, Card, Group, SegmentedControl, Stack, Table, Text, Title } from '@mantine/core';
import { useQueryClient } from '@tanstack/react-query';
import { IconCpu, IconFlag, IconFlask } from '@tabler/icons-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router';
import type { AgentDetail } from '@/api/types';
import { errorMessage } from '@/api/errors';
import { EmptyState, ErrorAlert } from '@/components/QueryState';
import { useRowAction } from '@/components/useRowLink';
import { formatDateTime } from '@/lib/format';
import { notifyError, notifyInfo } from '@/lib/notify';
import {
  isRunInProgress,
  summaryText,
  testKeys,
  useCreateRun,
  useTestCases,
  useTestRuns,
  type TestCaseSummary,
} from './api';
import { CaseDetail } from './CaseDetail';
import { ModelRunModal } from './ModelRunModal';
import { RunDetail } from './RunDetail';
import { RunsList } from './RunsList';

function passColor(c: TestCaseSummary) {
  const variants = c.last_run?.variants ?? [];
  if (!variants.length) return 'gray';
  const passed = variants.reduce((a, v) => a + Number(v.passed ?? 0), 0);
  const total = variants.reduce((a, v) => a + Number(v.total ?? 0), 0);
  if (total === 0) return 'gray';
  return passed === total ? 'green' : passed === 0 ? 'red' : 'yellow';
}

/** La pestaña Pruebas del agente: corridas (lista y detalle) y casos guardados (docs/features/CASOS_DE_PRUEBA.md). */
export function TestsTab({ agent }: { agent: AgentDetail }) {
  const cases = useTestCases(agent.id);
  const runs = useTestRuns(agent.id);
  const createRun = useCreateRun(agent.id);
  const qc = useQueryClient();
  const rowAction = useRowAction();
  const [params, setParams] = useSearchParams();
  const [openCase, setOpenCase] = useState<string | null>(null);
  const [modelsOpen, setModelsOpen] = useState(false);
  const view = params.get('vista') === 'casos' ? 'casos' : 'corridas';
  const runId = params.get('run');

  // La vista y la corrida abierta van en la URL: Atrás vuelve a la lista. Se conserva el resto (la pestaña).
  const go = (change: (p: URLSearchParams) => void) =>
    setParams((prev) => {
      const p = new URLSearchParams(prev);
      change(p);
      return p;
    });
  const openRun = (id: string) =>
    go((p) => {
      p.delete('vista');
      p.set('run', id);
    });
  const setView = (v: string) =>
    go((p) => {
      p.delete('run');
      if (v === 'casos') p.set('vista', 'casos');
      else p.delete('vista');
    });
  const detailPath = (id: string) => {
    const p = new URLSearchParams(params);
    p.delete('vista');
    p.set('run', id);
    return `?${p.toString()}`;
  };

  const runAll = (repetitions: number) =>
    createRun.mutate(
      { repetitions },
      {
        onSuccess: (run) => openRun(run.id),
        onError: (e) => {
          if (!isRunInProgress(e)) return notifyError(e, 'No se pudo correr');
          void qc.invalidateQueries({ queryKey: testKeys.runs(agent.id) });
          notifyInfo('Ya hay una corrida en curso: está primera en la lista.');
        },
      },
    );

  if ((agent.definition as { external?: unknown }).external)
    return (
      <Alert color="blue">
        Los casos de prueba no aplican a tu propio agente: el prompt y las herramientas son de tu endpoint.
      </Alert>
    );

  const list = cases.data ?? [];
  return (
    <Stack gap="md">
      <Group justify="space-between" wrap="wrap">
        <div>
          <Title order={4}>Pruebas</Title>
          <Text size="xs" c="dimmed">
            Conversaciones grabadas con chequeos: se corren contra la versión guardada o contra los cambios sin
            guardar. Informan, no bloquean, y nunca ejecutan una herramienta real.
          </Text>
        </div>
        {list.length > 0 && (
          <Group gap="xs">
            <Button variant="default" leftSection={<IconCpu size={16} />} onClick={() => setModelsOpen(true)}>
              Probar con otros modelos
            </Button>
            <Button variant="default" leftSection={<IconFlask size={16} />} onClick={() => runAll(5)} loading={createRun.isPending}>
              Correr todos 5×
            </Button>
            <Button variant="default" onClick={() => runAll(10)} loading={createRun.isPending}>
              10×
            </Button>
          </Group>
        )}
      </Group>

      {cases.isError && <Alert color="red">{errorMessage(cases.error)}</Alert>}
      {list.length === 0 && !cases.isPending && (
        <Card withBorder>
          <Text size="sm">
            Todavía no hay casos. Se crean desde una llamada (el botón «Crear caso de prueba» en cada respuesta del
            agente) o desde la pestaña <b>Probar</b>, en la respuesta que querés fijar.
          </Text>
        </Card>
      )}

      {!runId && (
        <SegmentedControl
          w="fit-content"
          value={view}
          onChange={setView}
          data={[
            { value: 'corridas', label: 'Corridas' },
            { value: 'casos', label: `Casos (${list.length})` },
          ]}
        />
      )}

      {runId && <RunDetail agentId={agent.id} runId={runId} onBack={() => setView('corridas')} />}

      {!runId && view === 'corridas' && (
        <>
          {runs.isError && <ErrorAlert error={runs.error} onRetry={() => void runs.refetch()} />}
          {runs.data && <RunsList runs={runs.data} detailPath={detailPath} />}
        </>
      )}

      {!runId && view === 'casos' &&
        (list.length === 0 ? (
          <EmptyState>Sin casos.</EmptyState>
        ) : (
          <Card withBorder p={0}>
            <Table.ScrollContainer minWidth={480}>
              <Table highlightOnHover>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Caso</Table.Th>
                    <Table.Th>Última corrida</Table.Th>
                    <Table.Th>Fecha</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {list.map((c) => (
                    <Table.Tr key={c.id} {...rowAction(() => setOpenCase(c.id))}>
                      <Table.Td>
                        <Group gap="xs">
                          <Button variant="transparent" c="inherit" p={0} h="auto" fw={600} onClick={() => setOpenCase(c.id)}>
                            {c.name}
                          </Button>
                          {c.known_failure && (
                            <Badge color="gray" leftSection={<IconFlag size={10} />}>
                              Falla conocida
                            </Badge>
                          )}
                        </Group>
                      </Table.Td>
                      <Table.Td>
                        <Badge color={passColor(c)}>{summaryText(c.last_run) || 'sin corridas'}</Badge>
                      </Table.Td>
                      <Table.Td>
                        <Text size="xs" c="dimmed">
                          {c.last_run ? formatDateTime(c.last_run.created_at) : `Creado ${formatDateTime(c.created_at)}`}
                        </Text>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          </Card>
        ))}

      <ModelRunModal agent={agent} opened={modelsOpen} onClose={() => setModelsOpen(false)} onStarted={openRun} />

      <CaseDetail
        agent={agent}
        caseId={openCase}
        opened={!!openCase}
        onClose={() => setOpenCase(null)}
        onDeleted={() => void cases.refetch()}
      />
    </Stack>
  );
}
