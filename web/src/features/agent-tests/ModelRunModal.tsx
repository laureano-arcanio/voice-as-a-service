import {
  Alert,
  Autocomplete,
  Button,
  Card,
  Group,
  Modal,
  SegmentedControl,
  Select,
  Stack,
  Switch,
  TagsInput,
  Text,
} from '@mantine/core';
import { IconPlus, IconTrash } from '@tabler/icons-react';
import { useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import { ApiError, errorMessage } from '@/api/errors';
import type { AgentDetail, LlmConnection, LlmModel } from '@/api/types';
import { useAtentinaModels, useLlmConnections, useLlmModels, useOpenRouterProviders } from '@/features/llm/api';
import { connectionLabel, LOCAL_LABEL } from '@/features/llm/labels';
import { notifyError, notifyInfo } from '@/lib/notify';
import { isRunInProgress, testKeys, useCreateRun, useTestCases } from './api';

const LOCAL = 'local';
const ATENTINA_PREFIX = 'atentina:';
const MAX_MODELS = 3;
const REPETITIONS = ['1', '3', '5', '10'];

type Row = { connection_id: string | null; model: string; providers: string[] };

const blankRow = (): Row => ({ connection_id: null, model: '', providers: [] });

/** Una fila del modal: la conexión, un modelo de Atentina o el default, su modelo y, en OpenRouter, los proveedores. */
function RowEditor({
  index,
  row,
  clientId,
  connections,
  models,
  onChange,
  onRemove,
}: {
  index: number;
  row: Row;
  clientId: string;
  connections: LlmConnection[];
  models: LlmModel[];
  onChange: (patch: Partial<Row>) => void;
  onRemove: (() => void) | null;
}) {
  const list = connections;
  const known = list.find((c) => c.id === row.connection_id);
  const kind = known?.kind;
  const providerModels = useLlmModels(clientId, known ? known.id : null);
  // El catálogo público de proveedores: solo en una conexión OpenRouter con modelo.
  const catalog = useOpenRouterProviders(kind === 'openrouter' ? row.model.trim() : '');
  const notFound = catalog.error instanceof ApiError && catalog.error.code === 'model_not_found';
  const options = [
    ...(models.length
      ? models.map((m) => ({
          value: m.is_default ? LOCAL : `${ATENTINA_PREFIX}${m.slug}`,
          label: m.is_default ? `${m.label} (predeterminado)` : m.label,
        }))
      : [{ value: LOCAL, label: LOCAL_LABEL }]),
    ...list.map((c) => ({ value: c.id, label: connectionLabel(c) })),
  ];
  const value = row.connection_id ?? (row.model ? `${ATENTINA_PREFIX}${row.model}` : LOCAL);

  const pick = (picked: string | null) => {
    if (!picked) return;
    if (picked === LOCAL) return onChange({ connection_id: null, model: '', providers: [] });
    if (picked.startsWith(ATENTINA_PREFIX))
      return onChange({ connection_id: null, model: picked.slice(ATENTINA_PREFIX.length), providers: [] });
    const connection = list.find((c) => c.id === picked);
    onChange({
      connection_id: picked,
      // Un slug de Atentina no sirve como modelo del proveedor: se propone el default de la conexión.
      model: known?.id === picked ? row.model : (connection?.default_model ?? ''),
      // El enrutado por proveedores es solo de OpenRouter: al cambiar de conexión no se arrastra.
      ...(connection?.kind !== 'openrouter' ? { providers: [] } : {}),
    });
  };

  return (
    <Card withBorder p="sm" data-testid={`model-row-${index}`}>
      <Stack gap="xs">
        <Group justify="space-between" gap="sm">
          <Text size="sm" fw={600}>
            Modelo {index + 1}
          </Text>
          {onRemove && (
            <Button
              size="compact-xs"
              variant="subtle"
              color="red"
              leftSection={<IconTrash size={14} />}
              onClick={onRemove}
              aria-label={`Quitar modelo ${index + 1}`}
            >
              Quitar
            </Button>
          )}
        </Group>
        <Group align="flex-end" wrap="wrap" gap="sm">
          <Select
            label="Contesta"
            data={options}
            value={value}
            onChange={pick}
            allowDeselect={false}
            style={{ flex: '1 1 220px' }}
          />
          {known && (
            <Autocomplete
              label="Modelo del proveedor"
              placeholder={known.default_model || 'nombre del modelo'}
              data={providerModels.data ?? []}
              value={row.model}
              onChange={(model) => onChange({ model })}
              limit={50}
              style={{ flex: '1 1 220px' }}
            />
          )}
        </Group>
        {known && providerModels.isError && (
          <Text size="xs" c="dimmed">
            No se pudo leer la lista de modelos del proveedor: escribí el nombre a mano.
          </Text>
        )}
        {known?.last_test_ok === false && (
          <Text size="xs" c="orange.8">
            La última prueba de la conexión falló
            {known.last_test_detail ? `: ${known.last_test_detail}` : ''}
          </Text>
        )}
        {notFound && (
          <Text size="xs" c="orange.8">
            El modelo no existe en OpenRouter.
          </Text>
        )}
        {kind === 'openrouter' && (
          <TagsInput
            label="Proveedores de OpenRouter"
            description="Opcional: quiénes atienden esta variante. Sin tags, elige OpenRouter."
            placeholder="p. ej. nebius/fp4"
            data={catalog.data?.map((p) => p.tag) ?? []}
            value={row.providers}
            onChange={(providers) => onChange({ providers })}
            maxTags={10}
            clearable
          />
        )}
      </Stack>
    </Card>
  );
}

/** «Probar con otros modelos»: corre la publicada con cada modelo, sin respaldo y sin guardar (T5, T6). */
export function ModelRunModal({
  agent,
  opened,
  onClose,
  onStarted,
}: {
  agent: AgentDetail;
  opened: boolean;
  onClose: () => void;
  /** Se lanzó la corrida: quien abre el modal puede mostrar su detalle. */
  onStarted?: (runId: string) => void;
}) {
  const connections = useLlmConnections(agent.client_id);
  const atentina = useAtentinaModels();
  const models = atentina.data ?? [];
  const cases = useTestCases(agent.id);
  const createRun = useCreateRun(agent.id);
  const qc = useQueryClient();
  const [rows, setRows] = useState<Row[]>([blankRow()]);
  const [repetitions, setRepetitions] = useState(5);
  const [withoutFallback, setWithoutFallback] = useState(false);

  const caseCount = cases.data?.length ?? 0;
  const variants = 1 + rows.length;
  const total = caseCount * variants * repetitions;
  const missingModel = rows.some((r) => r.connection_id && !r.model.trim());
  const canRun = !createRun.isPending && !missingModel && caseCount > 0;

  const update = (index: number, patch: Partial<Row>) =>
    setRows((prev) => prev.map((row, n) => (n === index ? { ...row, ...patch } : row)));

  const run = () => {
    createRun.mutate(
      {
        repetitions,
        models: rows.map((r) =>
          r.connection_id
            ? {
                connection_id: r.connection_id,
                model: r.model.trim(),
                ...(r.providers.length ? { providers: r.providers } : {}),
              }
            : r.model.trim()
              ? // Sin conexión y con model: un modelo de Atentina por slug (el default no lleva model).
                { connection_id: null, model: r.model.trim() }
              : { connection_id: null },
        ),
        published_fallback: !withoutFallback,
      },
      {
        onSuccess: (created) => {
          onClose();
          onStarted?.(created.id);
        },
        onError: (e) => {
          if (!isRunInProgress(e)) return notifyError(e, 'No se pudo correr');
          // La corrida activa va primera en la lista: se refresca y se cierra el modal.
          void qc.invalidateQueries({ queryKey: testKeys.runs(agent.id) });
          notifyInfo('Ya hay una corrida de pruebas en curso: está primera en la lista de corridas.');
          onClose();
        },
      },
    );
  };

  return (
    <Modal opened={opened} onClose={onClose} size="lg" title="Probar con otros modelos">
      <Stack gap="md">
        <Text size="sm" c="dimmed">
          Corre la versión publicada con cada modelo, al lado de la publicada y sin guardar nada. Estas variantes van
          sin el respaldo de Atentina: si el proveedor falla, la repetición falla.
        </Text>
        {rows.map((row, index) => (
          <RowEditor
            key={index}
            index={index}
            row={row}
            clientId={agent.client_id}
            connections={connections.data ?? []}
            models={models}
            onChange={(patch) => update(index, patch)}
            onRemove={rows.length > 1 ? () => setRows((prev) => prev.filter((_, n) => n !== index)) : null}
          />
        ))}
        <Group justify="space-between" wrap="wrap" gap="sm">
          <Button
            variant="default"
            size="xs"
            leftSection={<IconPlus size={16} />}
            onClick={() => setRows((prev) => [...prev, blankRow()])}
            disabled={rows.length >= MAX_MODELS}
          >
            Agregar modelo
          </Button>
          <Text size="xs" c="dimmed">
            {total} turnos ({caseCount} casos × {variants} variantes × {repetitions}{' '}
            {repetitions === 1 ? 'repetición' : 'repeticiones'})
          </Text>
        </Group>
        <Group gap="xl" wrap="wrap">
          <div>
            <Text size="xs" fw={600} mb={4}>
              Repeticiones
            </Text>
            <SegmentedControl
              value={String(repetitions)}
              onChange={(value) => setRepetitions(Number(value))}
              data={REPETITIONS.map((value) => ({ value, label: `${value}×` }))}
            />
          </div>
          <Switch
            label="Publicada sin respaldo"
            checked={withoutFallback}
            onChange={(e) => setWithoutFallback(e.currentTarget.checked)}
            mt="lg"
          />
        </Group>
        {missingModel && (
          <Text size="xs" c="red.7">
            Elegí el modelo de cada conexión.
          </Text>
        )}
        {connections.isError && <Alert color="red">{errorMessage(connections.error)}</Alert>}
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancelar
          </Button>
          <Button onClick={run} disabled={!canRun} loading={createRun.isPending}>
            Correr
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
