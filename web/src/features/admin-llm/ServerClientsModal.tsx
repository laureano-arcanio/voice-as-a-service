import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  PasswordInput,
  Stack,
  Table,
  Text,
  Title,
} from '@mantine/core';
import { IconInfoCircle } from '@tabler/icons-react';
import { useState } from 'react';
import { confirmAction } from '@/components/confirm';
import { Dash } from '@/components/Badges';
import { ModalSelect } from '@/components/ModalDropdown';
import { EmptyState, QueryState } from '@/components/QueryState';
import { useClients } from '@/features/clients/api';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  type InferenceServer,
  type ServerClient,
  useDeleteServerClient,
  usePutServerClient,
  useServerClients,
} from './api';

/** Clientes habilitados en un servidor restringido: la fila los habilita, con su key propia o la global del
 * servidor (docs/features/LLM_CONEXIONES.md, "Disponibilidad y keys por cliente"). La key se manda una vez y
 * después solo se ve `…last4`. */
export function ServerClientsModal({ server, onClose }: { server: InferenceServer; onClose: () => void }) {
  const list = useServerClients(server.id);
  const clients = useClients();
  const put = usePutServerClient(server.id);
  const remove = useDeleteServerClient(server.id);
  // Alta o rotación en curso: el cliente fijo (rotar) o elegido (agregar), y la key.
  const [form, setForm] = useState<{ client: ServerClient | null; clientId: string; apiKey: string } | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);

  const enabled = new Set((list.data ?? []).map((c) => c.client_id));
  const available = (clients.data ?? []).filter((c) => !enabled.has(c.id));

  const closeForm = () => setForm(null);
  const save = () => {
    if (!form) return;
    const clientId = form.client?.client_id ?? form.clientId;
    if (!clientId) return;
    put.mutate(
      { clientId, apiKey: form.apiKey },
      {
        onSuccess: () => {
          notifySuccess(form.client ? 'Key rotada.' : 'Cliente habilitado en el servidor.');
          closeForm();
        },
        onError: (e) => notifyError(e, 'No se pudo habilitar al cliente'),
      },
    );
  };

  const drop = async (c: ServerClient) => {
    if (
      !(await confirmAction({
        title: 'Quitar cliente del servidor',
        message: `¿Quitar a ${c.name}? Sus agentes con modelos de este servidor pasan al modelo predeterminado en el turno siguiente (hasta 30 s).`,
        confirmLabel: 'Quitar',
        danger: true,
      }))
    ) {
      return;
    }
    setRemoving(c.client_id);
    remove.mutate(c.client_id, {
      onSuccess: () => notifySuccess('Cliente quitado del servidor.'),
      onError: (e) => notifyError(e),
      onSettled: () => setRemoving(null),
    });
  };

  return (
    <Modal opened onClose={onClose} title={`Clientes habilitados · ${server.name}`} size="xl">
      <Stack gap="md">
        <Alert color="blue" icon={<IconInfoCircle size={18} />} title="El gasto se limita en la key, no acá">
          Los modelos de {server.kind === 'openrouter' ? 'OpenRouter' : 'este servidor'} solo los usan los clientes
          habilitados. El límite de gasto de cada uno se pone en su key del proveedor
          {server.kind === 'openrouter' ? ', en OpenRouter,' : ''} cuando la cargás acá: la plataforma no mide ni
          corta el gasto. Sin key propia, el cliente usa la global del servidor y comparte su límite.
        </Alert>

        <Group justify="space-between">
          <Title order={4}>Habilitados</Title>
          {!form && (
            <Button
              size="xs"
              onClick={() => setForm({ client: null, clientId: '', apiKey: '' })}
              disabled={available.length === 0}
            >
              Agregar cliente
            </Button>
          )}
        </Group>

        {form && (
          <Stack gap="xs" className="def-item" style={{ padding: 'var(--mantine-spacing-sm)' }}>
            {form.client ? (
              <Group gap="xs">
                <Text size="sm" c="dimmed">
                  Cliente
                </Text>
                <Text size="sm" fw={600}>
                  {form.client.name}
                </Text>
              </Group>
            ) : (
              <ModalSelect
                label="Cliente"
                description="Los que todavía no están habilitados en este servidor."
                placeholder="Elegí un cliente"
                data={available.map((c) => ({ value: c.id, label: c.name }))}
                value={form.clientId || null}
                onChange={(v) => setForm({ ...form, clientId: v ?? '' })}
                searchable
                autoComplete="off"
                required
              />
            )}
            <PasswordInput
              label="Key propia"
              description={
                form.client
                  ? `La actual es ${form.client.has_own_key ? `…${form.client.last4}` : 'la global del servidor'}. Se guarda cifrada y no se vuelve a mostrar.`
                  : 'Opcional: sin ella usa la clave global del servidor. Se guarda cifrada y solo se ve …last4.'
              }
              placeholder="sk-or-v1-…"
              value={form.apiKey}
              onChange={(e) => setForm({ ...form, apiKey: e.currentTarget.value })}
              autoComplete="new-password"
            />
            <Group justify="flex-end">
              <Button variant="default" size="xs" onClick={closeForm}>
                Cancelar
              </Button>
              <Button
                size="xs"
                loading={put.isPending}
                disabled={!(form.client ? form.apiKey.trim() : form.clientId)}
                onClick={save}
              >
                {form.client ? 'Rotar key' : 'Habilitar'}
              </Button>
            </Group>
          </Stack>
        )}

        <QueryState query={list}>
          {(rows) =>
            rows.length === 0 ? (
              <EmptyState>
                Sin clientes habilitados: los modelos de este servidor no los ve ningún cliente.
              </EmptyState>
            ) : (
              <Table.ScrollContainer minWidth={620}>
                <Table>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Cliente</Table.Th>
                      <Table.Th>Key</Table.Th>
                      <Table.Th ta="right">Acciones</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.map((c) => (
                      <Table.Tr key={c.client_id}>
                        <Table.Td>
                          <Text size="sm" fw={600}>
                            {c.name}
                          </Text>
                        </Table.Td>
                        <Table.Td>
                          {c.has_own_key ? (
                            <Group gap={6}>
                              <Text size="sm" className="mono">
                                …{c.last4}
                              </Text>
                              <Badge color="green">Key propia</Badge>
                            </Group>
                          ) : (
                            <Group gap={6}>
                              <Dash />
                              <Text size="xs" c="dimmed">
                                clave global del servidor
                              </Text>
                            </Group>
                          )}
                        </Table.Td>
                        <Table.Td ta="right" style={{ whiteSpace: 'nowrap' }}>
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            disabled={!!form}
                            onClick={() => setForm({ client: c, clientId: c.client_id, apiKey: '' })}
                          >
                            Rotar key
                          </Button>
                          <Button
                            size="compact-sm"
                            variant="subtle"
                            color="red"
                            loading={removing === c.client_id}
                            onClick={() => void drop(c)}
                          >
                            Quitar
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

        <Text size="xs" c="dimmed">
          La key se guarda cifrada y solo se ve `…last4` en esta pantalla del admin: el cliente no la ve, no la
          edita ni sabe que existe. Con <b>Rotar key</b> se reemplaza; sin key propia usa la global del servidor.
        </Text>
      </Stack>
    </Modal>
  );
}
