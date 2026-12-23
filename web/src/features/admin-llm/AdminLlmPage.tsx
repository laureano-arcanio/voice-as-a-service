import {
  Badge,
  Button,
  Card,
  Code,
  Group,
  Modal,
  SegmentedControl,
  Stack,
  Table,
  Text,
  Title,
  Tooltip,
} from '@mantine/core';
import { IconPlus } from '@tabler/icons-react';
import { useState } from 'react';
import { PageHeader } from '@/components/PageHeader';
import { EmptyState, QueryState } from '@/components/QueryState';
import { formatDateTime, formatNumber } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  type InferenceModel,
  type InferenceServer,
  type InferenceServerTest,
  type ModelTask,
  useInferenceModels,
  useInferenceServers,
  useTestInferenceModel,
  useTestInferenceServer,
} from './api';
import { REASONING_LABEL, SERVER_KIND_LABEL, TASK_LABEL } from './labels';
import { ModelModal } from './ModelModal';
import { ServerClientsModal } from './ServerClientsModal';
import { ServerModal } from './ServerModal';

/** El resultado de Probar un servidor: los modelos que sirve, tal cual los lista su API. */
function TestServerModal({
  server,
  result,
  onClose,
}: {
  server: InferenceServer;
  result: InferenceServerTest;
  onClose: () => void;
}) {
  const models = result.models ?? [];
  return (
    <Modal opened onClose={onClose} title={`Probar ${server.name}`} size="lg">
      <Stack>
        <Group gap="xs">
          {result.ok ? <Badge color="green">Responde</Badge> : <Badge color="red">No responde</Badge>}
          <Text size="sm">{result.detail}</Text>
        </Group>
        {models.length > 0 && (
          <Code block style={{ maxHeight: 320, overflow: 'auto' }}>
            {models.join('\n')}
          </Code>
        )}
        <Text size="xs" c="dimmed">
          El id de un modelo nuevo sale de esta lista; también se puede escribir a mano.
        </Text>
      </Stack>
    </Modal>
  );
}

function ServersCard() {
  const servers = useInferenceServers();
  const models = useInferenceModels();
  const testServer = useTestInferenceServer();
  const [modal, setModal] = useState<{ server: InferenceServer | null } | null>(null);
  const [clients, setClients] = useState<InferenceServer | null>(null);
  const [tested, setTested] = useState<{ server: InferenceServer; result: InferenceServerTest } | null>(null);
  const [testing, setTesting] = useState<string | null>(null);

  const countFor = (id: string) => (models.data ?? []).filter((m) => m.server_id === id).length;

  const runTest = (s: InferenceServer) => {
    setTesting(s.id);
    testServer.mutate(s.id, {
      onSuccess: (result) => setTested({ server: s, result }),
      onError: (e) => notifyError(e, 'No se pudo probar el servidor'),
      onSettled: () => setTesting(null),
    });
  };

  return (
    <Card>
      <Group justify="space-between" mb="xs">
        <Title order={4}>Servidores de inferencia</Title>
        <Button size="xs" leftSection={<IconPlus size={16} />} onClick={() => setModal({ server: null })}>
          Nuevo servidor
        </Button>
      </Group>
      <Text size="xs" c="dimmed" mb="sm">
        El vLLM propio y los externos (OpenRouter). La key se guarda cifrada y solo se ve `…last4`.
      </Text>
      <QueryState query={servers}>
        {(rows) =>
          rows.length === 0 ? (
            <EmptyState>Sin servidores: creá el primero para dar de alta modelos.</EmptyState>
          ) : (
            <Table.ScrollContainer minWidth={840}>
              <Table>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Nombre</Table.Th>
                    <Table.Th>URL</Table.Th>
                    <Table.Th>Key</Table.Th>
                    <Table.Th ta="right">Modelos</Table.Th>
                    <Table.Th>Estado</Table.Th>
                    <Table.Th ta="right">Acciones</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {rows.map((s) => (
                    <Table.Tr key={s.id}>
                      <Table.Td>
                        <Group gap={6} wrap="wrap">
                          <Text size="sm" fw={600}>
                            {s.name}
                          </Text>
                          <Badge color="gray">{SERVER_KIND_LABEL[s.kind]}</Badge>
                          {s.restricted && (
                            <Tooltip
                              label="Solo los clientes habilitados usan sus modelos."
                              withArrow
                            >
                              <Badge color="yellow">Restringido</Badge>
                            </Tooltip>
                          )}
                        </Group>
                      </Table.Td>
                      <Table.Td className="mono" style={{ wordBreak: 'break-all' }}>
                        {s.base_url}
                      </Table.Td>
                      <Table.Td>
                        {s.has_key ? (
                          <Text size="sm" className="mono">
                            …{s.last4}
                          </Text>
                        ) : (
                          <Text size="xs" c="dimmed">
                            clave interna
                          </Text>
                        )}
                      </Table.Td>
                      <Table.Td ta="right" className="mono">
                        {countFor(s.id)}
                      </Table.Td>
                      <Table.Td>
                        <Badge color={s.enabled ? 'green' : 'gray'}>{s.enabled ? 'Habilitado' : 'Deshabilitado'}</Badge>
                      </Table.Td>
                      <Table.Td ta="right" style={{ whiteSpace: 'nowrap' }}>
                        <Button
                          size="compact-sm"
                          variant="subtle"
                          loading={testing === s.id}
                          onClick={() => runTest(s)}
                        >
                          Probar
                        </Button>
                        {s.restricted && (
                          <Button size="compact-sm" variant="subtle" onClick={() => setClients(s)}>
                            Clientes
                          </Button>
                        )}
                        <Button size="compact-sm" variant="subtle" onClick={() => setModal({ server: s })}>
                          Editar
                        </Button>
                      </Table.Td>
                    </Table.Tr>
                  ))}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          )
        }
      </QueryState>
      {modal && (
        <ServerModal key={modal.server?.id ?? 'new'} server={modal.server} onClose={() => setModal(null)} />
      )}
      {clients && <ServerClientsModal server={clients} onClose={() => setClients(null)} />}
      {tested && (
        <TestServerModal server={tested.server} result={tested.result} onClose={() => setTested(null)} />
      )}
    </Card>
  );
}

function ModelsCard({ servers }: { servers: InferenceServer[] }) {
  const models = useInferenceModels(true);
  const test = useTestInferenceModel();
  const [view, setView] = useState<ModelTask>('chat');
  const [modal, setModal] = useState<{ model: InferenceModel | null; task?: ModelTask } | null>(null);
  const [testing, setTesting] = useState<string | null>(null);

  const serverName = (id: string) => servers.find((s) => s.id === id)?.name ?? '—';
  const embedding = view === 'embedding';
  const embeddingDefault = (models.data ?? []).find((m) => m.task === 'embedding' && m.is_default) ?? null;

  const runTest = (m: InferenceModel) => {
    setTesting(m.id);
    test.mutate(m.id, {
      onSuccess: (r) =>
        r.last_test_ok
          ? notifySuccess(`${r.label}: funciona (${r.last_test_detail}).`)
          : notifyError(r.last_test_detail, `${r.label}: falló la prueba`),
      onError: (e) => notifyError(e, 'No se pudo probar el modelo'),
      onSettled: () => setTesting(null),
    });
  };

  return (
    <Card>
      <Group justify="space-between" mb="xs">
        <Group gap="sm">
          <Title order={4}>Modelos</Title>
          <SegmentedControl
            size="xs"
            data={[
              { label: TASK_LABEL.chat, value: 'chat' },
              { label: TASK_LABEL.embedding, value: 'embedding' },
            ]}
            value={view}
            onChange={(v) => setView(v as ModelTask)}
          />
        </Group>
        <Button
          size="xs"
          leftSection={<IconPlus size={16} />}
          onClick={() => setModal({ model: null, task: view })}
          disabled={servers.length === 0}
        >
          Nuevo modelo
        </Button>
      </Group>
      <Text size="xs" c="dimmed" mb="sm">
        Cada modelo tiene un slug inmutable y un tipo (conversación o embeddings) que no se cambia. Hay un solo
        predeterminado de conversación —contesta cuando el agente no elige modelo y es el respaldo de todos— y
        uno solo de embeddings, el que usa la base de conocimiento de todos los clientes.
      </Text>
      <QueryState query={models}>
        {(rows) => {
          const shown = rows.filter((m) => m.task === view);
          if (rows.length === 0)
            return (
              <EmptyState>Sin modelos: creá uno sobre un servidor para poder elegirlo en un agente.</EmptyState>
            );
          if (shown.length === 0)
            return (
              <EmptyState>
                {embedding
                  ? 'Sin modelos de embeddings: creá uno para que la base de conocimiento busque por significado.'
                  : 'Sin modelos de conversación: creá uno para poder elegirlo en un agente.'}
              </EmptyState>
            );
          return (
            <Table.ScrollContainer minWidth={embedding ? 760 : 980}>
              <Table>
                <Table.Thead>
                  <Table.Tr>
                    <Table.Th>Modelo</Table.Th>
                    <Table.Th>Servidor</Table.Th>
                    <Table.Th>Id en el servidor</Table.Th>
                    {!embedding && <Table.Th>Razonamiento</Table.Th>}
                    <Table.Th>Estado</Table.Th>
                    <Table.Th>Prueba</Table.Th>
                    {!embedding && <Table.Th ta="right">Agentes</Table.Th>}
                    <Table.Th ta="right">Acciones</Table.Th>
                  </Table.Tr>
                </Table.Thead>
                <Table.Tbody>
                  {shown.map((m) => {
                    const reindexing = !!m.index && m.index.done < m.index.total;
                    return (
                      <Table.Tr key={m.id}>
                        <Table.Td>
                          <Group gap={6} wrap="wrap">
                            <Text size="sm" fw={600}>
                              {m.label}
                            </Text>
                            {m.is_default && <Badge color="blue">Predeterminado</Badge>}
                          </Group>
                          <Text size="xs" c="dimmed" className="mono">
                            {m.slug}
                          </Text>
                          {embedding && m.is_default && m.index && (
                            <Badge mt={4} size="sm" variant="light" color={reindexing ? 'yellow' : 'green'}>
                              {reindexing
                                ? `Recalculando ${formatNumber(m.index.done, 0)} de ${formatNumber(m.index.total, 0)}`
                                : 'Al día'}
                            </Badge>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <Text size="sm">{serverName(m.server_id)}</Text>
                        </Table.Td>
                        <Table.Td className="mono" style={{ wordBreak: 'break-all' }}>
                          {m.model}
                        </Table.Td>
                        {!embedding && (
                          <Table.Td>
                            <Text size="xs" c="dimmed">
                              {REASONING_LABEL[m.reasoning]}
                            </Text>
                          </Table.Td>
                        )}
                        <Table.Td>
                          <Badge color={m.enabled ? 'green' : 'gray'}>
                            {m.enabled ? 'Habilitado' : 'Deshabilitado'}
                          </Badge>
                        </Table.Td>
                        <Table.Td>
                          {m.last_test_ok == null ? (
                            <Badge color="gray">Sin probar</Badge>
                          ) : m.last_test_ok ? (
                            <Badge color="green">Funciona</Badge>
                          ) : (
                            <Badge color="red">Falló</Badge>
                          )}
                          {m.last_test_detail && (
                            <Text size="xs" c="dimmed">
                              {m.last_test_detail}
                            </Text>
                          )}
                          {m.last_test_at && (
                            <Text size="xs" c="dimmed">
                              {formatDateTime(m.last_test_at)}
                            </Text>
                          )}
                        </Table.Td>
                        {!embedding && (
                          <Table.Td ta="right" className="mono">
                            {m.used_by ?? 0}
                          </Table.Td>
                        )}
                        <Table.Td ta="right" style={{ whiteSpace: 'nowrap' }}>
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            loading={testing === m.id}
                            onClick={() => runTest(m)}
                          >
                            Probar
                          </Button>
                          <Button size="compact-sm" variant="subtle" onClick={() => setModal({ model: m })}>
                            Editar
                          </Button>
                        </Table.Td>
                      </Table.Tr>
                    );
                  })}
                </Table.Tbody>
              </Table>
            </Table.ScrollContainer>
          );
        }}
      </QueryState>
      {modal && (
        <ModelModal
          key={modal.model?.id ?? `new-${modal.task ?? 'chat'}`}
          model={modal.model}
          servers={servers}
          embeddingDefault={embeddingDefault}
          initialTask={modal.task}
          onClose={() => setModal(null)}
        />
      )}
    </Card>
  );
}

/** Administración > Modelos: el catálogo de inferencia de Atentina (servidores, modelos y clientes habilitados
 * en los restringidos). Solo admin; en "ver como cliente" la ruta no está. */
export function AdminLlmPage() {
  const servers = useInferenceServers();
  return (
    <>
      <PageHeader
        title="Modelos"
        description="Los servidores de inferencia de la plataforma y sus modelos: el predeterminado de conversación contesta cuando el agente no elige modelo y el de embeddings es el que usa la base de conocimiento."
      />
      <Stack gap="md">
        <ServersCard />
        <ModelsCard servers={servers.data ?? []} />
      </Stack>
    </>
  );
}
