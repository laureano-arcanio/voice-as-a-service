import { Autocomplete, Select, Stack, Text } from '@mantine/core';
import { useState } from 'react';
import type { FieldError } from '@/api/errors';
import type { LlmConnection, LlmModel, LlmProviderSpec } from '@/api/types';
import {
  useAtentinaModels,
  useLlmConnections,
  useLlmModels as useProviderModels,
  useLlmParams,
} from '@/features/llm/api';
import { connectionLabel, LOCAL_LABEL } from '@/features/llm/labels';
import { defaultModel, modelDefaults, modelSpecs } from '@/features/llm/models';
import { confirmParamsChange } from './confirmParams';
import type { AnalysisLlmDraft, Draft } from './draft';
import { GenerationEditor } from './GenerationEditor';

const SAME = 'same';
const LOCAL = 'local';
const ATENTINA_PREFIX = 'atentina:';

const paramsOf = (kind: string, providers: LlmProviderSpec[]) =>
  providers.find((p) => p.kind === kind)?.params ?? [];

/** Modelo de la extracción (`Analysis.llm`): el de la conversación, un modelo de Atentina o una conexión, con
 * su generación (los parámetros del agente no se aplican: son para conversar). */
export function AnalysisLlmEditor({
  draft,
  update,
  clientId,
  errors = [],
}: {
  draft: Draft;
  update: (fn: (d: Draft) => Draft) => void;
  clientId: string;
  errors?: FieldError[];
}) {
  const list = useLlmConnections(clientId);
  const catalog = useLlmParams();
  const atentina = useAtentinaModels();
  const connections = list.data ?? [];
  const models = atentina.data ?? [];
  const providers = catalog.data?.providers ?? [];
  const allSpecs = new Map(providers.flatMap((p) => p.params).map((s) => [s.name, s]));
  const local: Record<string, unknown> = catalog.data?.local_defaults ?? {};

  const llm = draft.analysis.llm;
  const [unlocked, setUnlocked] = useState(() => (llm?.generation.length ?? 0) > 0);
  const unlock = async () => {
    if (await confirmParamsChange()) setUnlocked(true);
  };

  const source: Source = llm
    ? llm.connection
      ? { type: 'connection', connection: connections.find((c) => c.id === llm.connection) }
      : { type: 'model', model: models.find((m) => m.slug === (llm.model || defaultModel(models)?.slug)) }
    : { type: 'same' };

  const value = !llm
    ? SAME
    : llm.connection ?? (llm.model ? `${ATENTINA_PREFIX}${llm.model}` : LOCAL);

  const options = [
    { value: SAME, label: 'El de la conversación' },
    ...(models.length
      ? models.map((m) => ({
          value: m.is_default ? LOCAL : `${ATENTINA_PREFIX}${m.slug}`,
          label: m.is_default ? `${m.label} (predeterminado)` : m.label,
        }))
      : [{ value: LOCAL, label: LOCAL_LABEL }]),
    ...connections.map((c) => ({ value: c.id, label: connectionLabel(c) })),
    ...(llm?.connection && !connections.find((c) => c.id === llm.connection)
      ? [{ value: llm.connection, label: 'Conexión dada de baja', disabled: true }]
      : []),
    ...(!llm?.connection && llm?.model && !models.some((m) => m.slug === llm.model)
      ? [{ value: `${ATENTINA_PREFIX}${llm.model}`, label: 'Modelo no disponible', disabled: true }]
      : []),
  ];

  const setLlm = (next: AnalysisLlmDraft | null) =>
    update((d) => ({ ...d, analysis: { ...d.analysis, llm: next } }));

  const pick = (picked: string | null) => {
    if (!picked) return;
    const generation = llm?.generation ?? [];
    if (picked === SAME) return setLlm(null);
    if (picked === LOCAL) return setLlm({ connection: null, model: '', generation });
    if (picked.startsWith(ATENTINA_PREFIX))
      return setLlm({
        connection: null,
        model: picked.slice(ATENTINA_PREFIX.length),
        generation,
      });
    const connection = connections.find((c) => c.id === picked);
    setLlm({ connection: picked, model: connection?.default_model ?? '', generation });
  };

  const setModel = (model: string) => {
    if (llm) setLlm({ ...llm, model });
  };

  const providerModels = useProviderModels(clientId, llm?.connection ?? null);
  const connection = llm?.connection
    ? connections.find((c) => c.id === llm.connection)
    : undefined;
  const specs =
    source.type === 'model'
      ? source.model
        ? modelSpecs(source.model, allSpecs)
        : paramsOf('vllm', providers)
      : source.type === 'connection'
        ? paramsOf(connection?.kind ?? 'vllm', providers)
        : [];
  const defaults =
    source.type === 'model'
      ? source.model
        ? modelDefaults(source.model)
        : local
      : {};
  const llmError = errors.find((e) => e.path.startsWith('analysis.llm'))?.message;

  return (
    <Stack gap="xs">
      <Select
        label="Modelo de la extracción"
        description="El de la conversación es el que contesta el turno; elegí otro para extraer con un modelo aparte. Los parámetros del agente no se aplican: usa los del modelo o los de acá."
        data={options}
        value={value}
        onChange={pick}
        allowDeselect={false}
        maw={420}
        error={llmError}
      />
      {llm?.connection && (
        <Autocomplete
          label="Modelo del proveedor"
          placeholder={connection?.default_model || 'nombre del modelo'}
          data={providerModels.data ?? []}
          value={llm.model}
          onChange={setModel}
          limit={50}
          maw={420}
        />
      )}
      {llm?.connection && providerModels.isError && (
        <Text size="xs" c="dimmed">
          No se pudo leer la lista de modelos del proveedor: escribí el nombre a mano.
        </Text>
      )}
      {source.type === 'model' && llm?.model && !source.model && (
        <Text size="xs" c="orange.8">
          Este modelo no está disponible para el cliente: la extracción usa el default de Atentina.
        </Text>
      )}
      {llm && (
        <GenerationEditor
          rows={llm.generation}
          specs={specs}
          allSpecs={allSpecs}
          defaults={defaults}
          unlocked={unlocked}
          onUnlock={unlock}
          onChange={(generation) => setLlm({ ...llm, generation })}
          label="Parámetros de la extracción"
          notApplies="No lo usa el modelo de la extracción: se descarta."
        />
      )}
    </Stack>
  );
}

type Source =
  | { type: 'same' }
  | { type: 'model'; model: LlmModel | undefined }
  | { type: 'connection'; connection: LlmConnection | undefined };
