import {
  ActionIcon,
  Badge,
  Button,
  Card,
  Group,
  Pagination,
  Select,
  Stack,
  Switch,
  Table,
  Text,
  TextInput,
  Tooltip,
} from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import {
  IconFileImport,
  IconPencil,
  IconPlus,
  IconSearch,
  IconTrash,
} from '@tabler/icons-react';
import { useState } from 'react';
import { useSearchParams } from 'react-router';
import { Dash } from '@/components/Badges';
import { confirmAction } from '@/components/confirm';
import { EmptyState, QueryState } from '@/components/QueryState';
import { useIsClientAdmin } from '@/features/auth/useIsClientAdmin';
import { formatNumber } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  ENTRIES_PAGE,
  type KnowledgeBase,
  type KnowledgeEntry,
  useDeleteKnowledgeBase,
  useDeleteKnowledgeEntry,
  useKnowledgeBases,
  useKnowledgeEntries,
  useUpdateKnowledgeEntry,
} from './api';
import { BaseModal, EntryModal, ImportModal, SearchModal } from './EntriesModals';

const SOURCE_LABEL: Record<string, string> = {
  manual: 'Manual',
  gap: 'Hueco',
  import: 'Importada',
};

type Dialog =
  | { kind: 'base' }
  | { kind: 'entry'; entry: KnowledgeEntry | null }
  | { kind: 'import' }
  | { kind: 'search' }
  | null;

const EMPTY: KnowledgeBase[] = [];

/** Pestaña Entradas: bases, tabla de entradas con buscador, alta/edición, import e prueba de búsqueda. */
export function EntriesTab({ clientId }: { clientId: string }) {
  const isAdmin = useIsClientAdmin();
  const bases = useKnowledgeBases(clientId);
  const list = bases.data ?? EMPTY;
  const [params] = useSearchParams();
  const wantedBase = params.get('base');
  const [picked, setPicked] = useState<string | null>(wantedBase);
  const [search, setSearch] = useState('');
  const [q] = useDebouncedValue(search.trim(), 300);
  const [dialog, setDialog] = useState<Dialog>(null);

  // Una base borrada cae a la primera; la página se reinicia al cambiar de base o de búsqueda.
  const base = list.find((b) => b.slug === picked) ?? list[0];
  const slug = base?.slug;
  const filterKey = `${slug ?? ''}|${q}`;
  const [pageState, setPageState] = useState<{ key: string; offset: number }>({
    key: filterKey,
    offset: 0,
  });
  const offset = pageState.key === filterKey ? pageState.offset : 0;

  const entries = useKnowledgeEntries(clientId, slug, q, offset);
  const update = useUpdateKnowledgeEntry(clientId, slug ?? '');
  const remove = useDeleteKnowledgeEntry(clientId, slug ?? '');
  const removeBase = useDeleteKnowledgeBase(clientId);

  const page = Math.floor(offset / ENTRIES_PAGE) + 1;
  const total = entries.data?.total ?? 0;

  const deleteBase = async (b: KnowledgeBase) => {
    const ok = await confirmAction({
      title: `¿Borrar la base ${b.name}?`,
      message: 'Se borran sus entradas y los agentes dejan de consultarla.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (!ok) return;
    removeBase.mutate(b.slug, {
      onSuccess: () => {
        notifySuccess('Base borrada.');
        setPicked(null);
      },
      onError: (e) => notifyError(e, 'No se pudo borrar la base'),
    });
  };

  const toggle = (e: KnowledgeEntry, enabled: boolean) =>
    update.mutate(
      { entryId: e.id, body: { enabled } },
      {
        onSuccess: () => notifySuccess(enabled ? 'Entrada activada.' : 'Entrada desactivada.'),
        onError: (err) => notifyError(err, 'No se pudo actualizar la entrada'),
      },
    );

  const deleteEntry = async (e: KnowledgeEntry) => {
    const ok = await confirmAction({
      title: `¿Borrar la entrada "${e.title}"?`,
      message: 'Los agentes dejan de encontrarla. Las conversaciones pasadas se conservan.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (!ok) return;
    remove.mutate(e.id, {
      onSuccess: () => notifySuccess('Entrada borrada.'),
      onError: (err) => notifyError(err, 'No se pudo borrar la entrada'),
    });
  };

  const modals = (
    <>
      {dialog?.kind === 'base' && (
        <BaseModal
          clientId={clientId}
          existingSlugs={list.map((b) => b.slug)}
          onClose={() => setDialog(null)}
          onCreated={(newSlug) => setPicked(newSlug)}
        />
      )}
      {dialog?.kind === 'entry' && slug && (
        <EntryModal
          clientId={clientId}
          slug={slug}
          entry={dialog.entry}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === 'import' && slug && (
        <ImportModal clientId={clientId} slug={slug} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'search' && (
        <SearchModal clientId={clientId} bases={list} onClose={() => setDialog(null)} />
      )}
    </>
  );

  return (
    <>
      <QueryState query={bases}>
        {(rows) =>
          rows.length === 0 ? (
            <Card>
              <Stack gap="sm" align="center">
                <EmptyState>
                  {isAdmin
                    ? 'Todavía no hay bases de conocimiento. Creá una para cargar lo que tu empresa responde: precios, horarios, requisitos.'
                    : 'Todavía no hay bases de conocimiento. Pedile a un Admin que cree una.'}
                </EmptyState>
                {isAdmin && (
                  <Button leftSection={<IconPlus size={18} />} onClick={() => setDialog({ kind: 'base' })}>
                    Crear base
                  </Button>
                )}
              </Stack>
            </Card>
          ) : (
            <Card>
              <Stack gap="md">
                <Group justify="space-between" align="flex-end" gap="sm" wrap="wrap">
                  <Group gap="sm" align="flex-end" wrap="wrap">
                    <Select
                      label="Base"
                      data={rows.map((b) => ({ value: b.slug, label: `${b.name} (${b.slug})` }))}
                      value={base?.slug ?? null}
                      onChange={setPicked}
                      allowDeselect={false}
                      searchable
                      w={280}
                    />
                    {isAdmin && (
                      <Button
                        variant="default"
                        leftSection={<IconPlus size={16} />}
                        onClick={() => setDialog({ kind: 'base' })}
                      >
                        Nueva base
                      </Button>
                    )}
                    {isAdmin && base && (
                      <Tooltip
                        label={
                          base.used_by.length
                            ? `La usan los agentes: ${base.used_by.map((a) => a.name).join(', ')}. Sacala de cada uno antes.`
                            : 'Borrar la base y sus entradas'
                        }
                        withArrow
                      >
                        <span>
                          <Button
                            variant="subtle"
                            color="red"
                            size="compact-sm"
                            leftSection={<IconTrash size={16} />}
                            disabled={base.used_by.length > 0}
                            loading={removeBase.isPending}
                            onClick={() => void deleteBase(base)}
                          >
                            Borrar base
                          </Button>
                        </span>
                      </Tooltip>
                    )}
                  </Group>
                  <Group gap="xs">
                    <Button
                      variant="default"
                      leftSection={<IconSearch size={16} />}
                      onClick={() => setDialog({ kind: 'search' })}
                    >
                      Probar búsqueda
                    </Button>
                    <Button
                      variant="default"
                      leftSection={<IconFileImport size={16} />}
                      onClick={() => setDialog({ kind: 'import' })}
                    >
                      Importar CSV
                    </Button>
                    <Button leftSection={<IconPlus size={18} />} onClick={() => setDialog({ kind: 'entry', entry: null })}>
                      Nueva entrada
                    </Button>
                  </Group>
                </Group>
                {base && (base.description || base.used_by.length > 0) && (
                  <Text size="xs" c="dimmed">
                    {base.description}
                    {base.description && base.used_by.length > 0 ? ' · ' : ''}
                    {base.used_by.length > 0
                      ? `La usan: ${base.used_by.map((a) => a.name).join(', ')}`
                      : ''}
                  </Text>
                )}
                <TextInput
                  aria-label="Buscar entradas"
                  placeholder="Buscar por pregunta o respuesta"
                  leftSection={<IconSearch size={16} />}
                  value={search}
                  onChange={(e) => setSearch(e.currentTarget.value)}
                  maw={360}
                />
                <QueryState query={entries}>
                  {(data) =>
                    data.items.length === 0 ? (
                      <EmptyState>
                        {q
                          ? `No hay entradas que coincidan con "${q}".`
                          : 'Esta base no tiene entradas todavía. Agregá la primera respuesta para que el agente la use.'}
                      </EmptyState>
                    ) : (
                      <>
                        <Table.ScrollContainer minWidth={760}>
                          <Table>
                            <Table.Thead>
                              <Table.Tr>
                                <Table.Th>Pregunta</Table.Th>
                                <Table.Th>Respuesta</Table.Th>
                                <Table.Th>Estado</Table.Th>
                                <Table.Th>Origen</Table.Th>
                                <Table.Th />
                              </Table.Tr>
                            </Table.Thead>
                            <Table.Tbody>
                              {data.items.map((e) => (
                                <Table.Tr key={e.id}>
                                  <Table.Td>
                                    <Text size="sm" fw={600}>
                                      {e.title}
                                    </Text>
                                  </Table.Td>
                                  <Table.Td>
                                    {e.content ? (
                                      <Text size="sm" c="dimmed" lineClamp={1} maw={360} title={e.content}>
                                        {e.content}
                                      </Text>
                                    ) : (
                                      <Dash />
                                    )}
                                  </Table.Td>
                                  <Table.Td>
                                    <Switch
                                      size="sm"
                                      checked={e.enabled}
                                      label={e.enabled ? 'Activa' : 'Inactiva'}
                                      aria-label={`Activar ${e.title}`}
                                      onChange={(ev) => toggle(e, ev.currentTarget.checked)}
                                    />
                                  </Table.Td>
                                  <Table.Td>
                                    <Badge color="gray">{SOURCE_LABEL[e.source] ?? e.source}</Badge>
                                  </Table.Td>
                                  <Table.Td>
                                    <Group gap={4} justify="flex-end" wrap="nowrap">
                                      <Tooltip label="Editar" withArrow>
                                        <ActionIcon
                                          variant="subtle"
                                          color="gray"
                                          aria-label={`Editar ${e.title}`}
                                          onClick={() => setDialog({ kind: 'entry', entry: e })}
                                        >
                                          <IconPencil size={16} />
                                        </ActionIcon>
                                      </Tooltip>
                                      <Tooltip label="Borrar" withArrow>
                                        <ActionIcon
                                          variant="subtle"
                                          color="red"
                                          aria-label={`Borrar ${e.title}`}
                                          onClick={() => void deleteEntry(e)}
                                        >
                                          <IconTrash size={16} />
                                        </ActionIcon>
                                      </Tooltip>
                                    </Group>
                                  </Table.Td>
                                </Table.Tr>
                              ))}
                            </Table.Tbody>
                          </Table>
                        </Table.ScrollContainer>
                        {total > ENTRIES_PAGE && (
                          <Group justify="space-between" align="center">
                            <Text size="xs" c="dimmed">
                              {formatNumber(total, 0)} entradas
                            </Text>
                            <Pagination
                              total={Math.ceil(total / ENTRIES_PAGE)}
                              value={page}
                              onChange={(p) =>
                                setPageState({ key: filterKey, offset: (p - 1) * ENTRIES_PAGE })
                              }
                            />
                          </Group>
                        )}
                      </>
                    )
                  }
                </QueryState>
              </Stack>
            </Card>
          )
        }
      </QueryState>
      {modals}
    </>
  );
}
