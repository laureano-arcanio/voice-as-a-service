import {
  Alert,
  Button,
  Group,
  Modal,
  Stack,
  Switch,
  TagsInput,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { IconInfoCircle } from '@tabler/icons-react';
import { useEffect, useState } from 'react';
import type { LlmParamSpec, LlmProviderSpec } from '@/api/types';
import { confirmAction } from '@/components/confirm';
import { ModalAutocomplete, ModalMultiSelect, ModalSelect } from '@/components/ModalDropdown';
import { blankParam, type ParamDraft } from '@/features/agents/draft';
import { GenerationEditor } from '@/features/agents/GenerationEditor';
import { useOpenRouterProviders, useLlmParams } from '@/features/llm/api';
import { formatNumber } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  type InferenceModel,
  type InferenceModelIn,
  type InferenceModelPatch,
  type InferenceReindexPreview,
  type ModelTask,
  type InferenceServer,
  type Reasoning,
  type ServerKind,
  useCreateInferenceModel,
  useReindexPreview,
  useTestInferenceServer,
  useUpdateInferenceModel,
} from './api';
import { REASONING_HELP, REASONING_LABEL, TASK_HELP, TASK_LABEL } from './labels';

const REASONINGS: Reasoning[] = ['template', 'effort', 'none'];
const TASKS: ModelTask[] = ['chat', 'embedding'];
const SLUG = /^[a-z0-9][a-z0-9._-]{0,63}$/;

const toRows = (raw: Record<string, unknown> | null | undefined): ParamDraft[] =>
  Object.entries(raw ?? {}).flatMap(([name, value]) =>
    typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean'
      ? [blankParam(name, value)]
      : [],
  );

const rowsToValues = (rows: ParamDraft[], accepted: Set<string>): Record<string, unknown> =>
  Object.fromEntries(rows.filter((r) => accepted.has(r.name) && r.value !== '').map((r) => [r.name, r.value]));

const formatUsd = (x: number): string =>
  x.toLocaleString('es-AR', { minimumFractionDigits: 2, maximumFractionDigits: 4 });

/** El aviso antes de recalcular los embeddings de todos los clientes (filas, tokens y costo si se conoce). */
function reindexMessage(preview: InferenceReindexPreview): string {
  const tokens =
    preview.cost_usd != null
      ? `~${formatNumber(preview.tokens, 0)} tokens, ~US$ ${formatUsd(preview.cost_usd)}`
      : `~${formatNumber(preview.tokens, 0)} tokens`;
  return (
    `Se recalculan ${formatNumber(preview.entries, 0)} entradas y ${formatNumber(preview.gaps, 0)} huecos de ` +
    `todos los clientes (${tokens}). Mientras tanto, la búsqueda por significado solo ve lo recalculado; ` +
    'la búsqueda por palabras ve todo.'
  );
}

/** Los parámetros que acepta el servidor (app/services/inference_catalog.py, `_accepted`). */
function paramsForKind(kind: ServerKind, providers: LlmProviderSpec[]): LlmParamSpec[] {
  const kinds = kind === 'openrouter' ? ['openrouter'] : ['vllm', 'openai_compatible'];
  const seen = new Map<string, LlmParamSpec>();
  for (const k of kinds)
    for (const spec of providers.find((p) => p.kind === k)?.params ?? [])
      if (!seen.has(spec.name)) seen.set(spec.name, spec);
  return [...seen.values()];
}

const onlyOf = (raw: InferenceModel['provider'] | undefined): string[] =>
  Array.isArray(raw?.only) ? raw.only.filter((t): t is string => typeof t === 'string') : [];
const providerFlag = (raw: InferenceModel['provider'] | undefined, key: string): boolean =>
  raw?.[key] !== false;

/** Alta y edición de un modelo del catálogo. El slug y el tipo son inmutables; los defaults de chat se editan
 * con el mismo editor de parámetros del agente y los de embeddings solo llevan su prefijo de consulta. */
export function ModelModal({
  model,
  servers,
  embeddingDefault,
  initialTask,
  onClose,
}: {
  model: InferenceModel | null;
  servers: InferenceServer[];
  embeddingDefault?: InferenceModel | null;
  initialTask?: ModelTask;
  onClose: () => void;
}) {
  const editing = model !== null;
  const create = useCreateInferenceModel();
  const update = useUpdateInferenceModel();
  const preview = useReindexPreview();
  const readServer = useTestInferenceServer();
  const catalog = useLlmParams();
  const providers = catalog.data?.providers ?? [];
  const allSpecs = new Map(providers.flatMap((p) => p.params).map((s) => [s.name, s]));

  const [task, setTask] = useState<ModelTask>(model?.task ?? initialTask ?? 'chat');
  const [slug, setSlug] = useState(model?.slug ?? '');
  const [label, setLabel] = useState(model?.label ?? '');
  const [description, setDescription] = useState(model?.description ?? '');
  const [serverId, setServerId] = useState(model?.server_id ?? servers[0]?.id ?? '');
  const [modelId, setModelId] = useState(model?.model ?? '');
  const [reasoning, setReasoning] = useState<Reasoning>(model?.reasoning ?? 'none');
  const [params, setParams] = useState<string[]>(model?.params ?? []);
  const [defaults, setDefaults] = useState<ParamDraft[]>(() => toRows(model?.defaults));
  const [thinking, setThinking] = useState<ParamDraft[]>(() => toRows(model?.thinking_defaults));
  const [queryPrefix, setQueryPrefix] = useState(model?.query_prefix ?? '');
  const [only, setOnly] = useState<string[]>(() => onlyOf(model?.provider));
  const [allowFallbacks, setAllowFallbacks] = useState(() => providerFlag(model?.provider, 'allow_fallbacks'));
  const [requireParameters, setRequireParameters] = useState(() =>
    providerFlag(model?.provider, 'require_parameters'),
  );
  const [isDefault, setIsDefault] = useState(model?.is_default ?? false);
  const [enabled, setEnabled] = useState(model?.enabled ?? true);
  const [preparing, setPreparing] = useState(false);
  const [servedFor, setServedFor] = useState<{ serverId: string; models: string[] } | null>(null);
  const served = servedFor?.serverId === serverId ? servedFor.models : [];

  const embedding = task === 'embedding';
  const server = servers.find((s) => s.id === serverId);
  const kind: ServerKind = server?.kind ?? 'openai_compatible';
  const openrouter = kind === 'openrouter';
  const specs = paramsForKind(kind, providers);
  const providerQuery = useOpenRouterProviders(!embedding && openrouter ? modelId.trim() : '');
  const available = new Set(specs.map((s) => s.name));

  // Los modelos que sirve el servidor, para elegir el id de la lista o escribirlo.
  const { mutate: read } = readServer;
  useEffect(() => {
    if (!serverId) return;
    read(serverId, { onSuccess: (r) => setServedFor({ serverId, models: r.models ?? [] }) });
  }, [serverId, read]);

  const pickServer = (id: string) => {
    setServerId(id);
    const nextKind = servers.find((s) => s.id === id)?.kind ?? 'openai_compatible';
    if (!providers.length) return;
    const accepted = new Set(paramsForKind(nextKind, providers).map((s) => s.name));
    setParams((names) => names.filter((n) => accepted.has(n)));
    setDefaults((rows) => rows.filter((r) => accepted.has(r.name)));
    setThinking((rows) => rows.filter((r) => accepted.has(r.name)));
  };

  const fixedDefault = !!model?.is_default;
  // El default de chat va en un servidor propio no restringido; el de embeddings puede estar en OpenRouter.
  const canDefault =
    !!server && server.enabled && (embedding || (!server.restricted && server.kind === 'openai_compatible'));
  const valid = !!label.trim() && !!serverId && !!modelId.trim() && (editing || SLUG.test(slug));
  const needsReindex =
    embedding &&
    isDefault &&
    (editing
      ? (!model.is_default || modelId.trim() !== model.model || serverId !== model.server_id)
      : !!embeddingDefault);

  const done = (m: InferenceModel) => {
    notifySuccess(`Modelo "${m.label}" ${editing ? 'guardado' : 'creado'}.`);
    onClose();
  };
  const fail = (e: unknown) => notifyError(e, editing ? 'No se pudo guardar el modelo' : 'No se pudo crear el modelo');

  const submit = async () => {
    if (!valid || preparing) return;
    if (needsReindex) {
      const target = editing ? model : embeddingDefault;
      if (target) {
        setPreparing(true);
        try {
          const result = await preview.mutateAsync({ id: target.id, model: modelId.trim() });
          const confirmed = await confirmAction({
            title: 'Recalcular embeddings',
            message: reindexMessage(result),
            confirmLabel: 'Confirmar',
          });
          if (!confirmed) return;
        } catch (e) {
          notifyError(e, 'No se pudo calcular el recálculo de embeddings');
          return;
        } finally {
          setPreparing(false);
        }
      }
    }
    const body = embedding
      ? {
          label: label.trim(),
          description: description.trim(),
          server_id: serverId,
          model: modelId.trim(),
          provider: null,
          reasoning: 'none' as Reasoning,
          params: [],
          defaults: {},
          thinking_defaults: {},
          query_prefix: queryPrefix,
          is_default: isDefault,
          enabled,
        }
      : (() => {
          const accepted = new Set(params);
          const provider =
            openrouter && only.length
              ? { only, allow_fallbacks: allowFallbacks, require_parameters: requireParameters }
              : null;
          return {
            label: label.trim(),
            description: description.trim(),
            server_id: serverId,
            model: modelId.trim(),
            provider,
            reasoning,
            params,
            defaults: rowsToValues(defaults, accepted),
            thinking_defaults: rowsToValues(thinking, accepted),
            is_default: isDefault,
            enabled,
          };
        })();
    if (editing) {
      const patch: InferenceModelPatch = body;
      update.mutate({ id: model.id, body: patch }, { onSuccess: done, onError: fail });
    } else {
      const created: InferenceModelIn = { slug: slug.trim(), task, ...body };
      create.mutate(created, { onSuccess: done, onError: fail });
    }
  };

  return (
    <Modal opened onClose={onClose} title={editing ? 'Editar modelo' : 'Nuevo modelo'} size="xl">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <Stack>
          <Group grow align="flex-start">
            <TextInput
              label="Slug"
              description={
                editing
                  ? 'Inmutable: es lo que guarda la definición del agente.'
                  : 'Inmutable: minúsculas, números, punto, guion y guion bajo; hasta 64. Es lo que guarda la definición del agente.'
              }
              placeholder="glm-5.3-flash"
              value={slug}
              onChange={(e) => setSlug(e.currentTarget.value)}
              disabled={editing}
              required
              data-autofocus={!editing}
            />
            <TextInput
              label="Nombre"
              description="El que ven el admin y los selectores."
              placeholder="GLM 5.3 Flash"
              value={label}
              onChange={(e) => setLabel(e.currentTarget.value)}
              maxLength={100}
              required
            />
          </Group>
          <Textarea
            label="Descripción"
            description="Opcional: para qué sirve o cuándo elegirlo."
            value={description}
            onChange={(e) => setDescription(e.currentTarget.value)}
            autosize
            minRows={2}
            maxLength={2000}
          />
          <ModalSelect
            label="Tipo"
            description={TASK_HELP[task]}
            data={TASKS.map((t) => ({ value: t, label: TASK_LABEL[t] }))}
            value={task}
            onChange={(v) => v && setTask(v as ModelTask)}
            allowDeselect={false}
            required
            disabled={editing}
          />
          <Group grow align="flex-start">
            <ModalSelect
              label="Servidor"
              description={server?.restricted ? 'Restringido: solo sus clientes habilitados.' : 'Para todos los clientes.'}
              data={servers.map((s) => ({
                value: s.id,
                label: `${s.name}${s.restricted ? ' (restringido)' : ''}`,
              }))}
              value={serverId || null}
              onChange={(v) => v && pickServer(v)}
              allowDeselect={false}
              required
            />
            <ModalAutocomplete
              label="Modelo en el servidor"
              description={
                readServer.isPending
                  ? 'Leyendo los modelos que sirve…'
                  : readServer.isError
                    ? 'No se pudo leer la lista: escribí el id a mano.'
                    : 'De los que sirve el servidor, o escrito a mano.'
              }
              placeholder="z-ai/glm-5.3-flash"
              data={served}
              value={modelId}
              onChange={setModelId}
              limit={50}
              required
            />
          </Group>
          {embedding && (
            <Textarea
              label="Prefijo de la consulta"
              description="Se antepone solo a la consulta (no a las entradas): Qwen3-Embedding lo pide. Cambiarlo no recalcula los embeddings."
              placeholder="Instruct: … Query:"
              value={queryPrefix}
              onChange={(e) => setQueryPrefix(e.currentTarget.value)}
              autosize
              minRows={2}
              maxLength={500}
            />
          )}
          {!embedding && (
            <>
              <ModalSelect
                label="Razonamiento"
                description={REASONING_HELP[reasoning]}
                data={REASONINGS.map((r) => ({ value: r, label: REASONING_LABEL[r] }))}
                value={reasoning}
                onChange={(v) => v && setReasoning(v as Reasoning)}
                allowDeselect={false}
              />
              <ModalMultiSelect
                label="Parámetros aceptados"
                description="Los que acepta el servidor para este modelo. Solo se puede dar valor a estos."
                data={specs.map((s) => ({ value: s.name, label: s.label }))}
                value={params}
                onChange={setParams}
                searchable
                clearable
              />
              <GenerationEditor
                rows={defaults}
                specs={params.filter((n) => available.has(n)).flatMap((n) => allSpecs.get(n) ?? [])}
                allSpecs={allSpecs}
                defaults={{}}
                unlocked
                onUnlock={() => {}}
                onChange={setDefaults}
                label="Valores por defecto"
                notApplies="No está entre los parámetros aceptados: se descarta."
                values
              />
              {reasoning === 'template' && (
                <GenerationEditor
                  rows={thinking}
                  specs={params.filter((n) => available.has(n)).flatMap((n) => allSpecs.get(n) ?? [])}
                  allSpecs={allSpecs}
                  defaults={{}}
                  unlocked
                  onUnlock={() => {}}
                  onChange={setThinking}
                  label="Valores con el razonamiento prendido"
                  notApplies="No está entre los parámetros aceptados: se descarta."
                  values
                />
              )}
              {openrouter && (
                <Stack gap={4}>
                  <TagsInput
                    label="Proveedores de OpenRouter"
                    description="Qué proveedores pueden atender este modelo. Sin tags, elige OpenRouter."
                    placeholder="p. ej. nebius/fp4"
                    data={providerQuery.data?.map((p) => p.tag) ?? []}
                    value={only}
                    onChange={setOnly}
                    maxTags={10}
                    clearable
                  />
                  <Group gap="lg" wrap="wrap">
                    <Switch
                      label="Permitir otros proveedores"
                      checked={allowFallbacks}
                      onChange={(e) => setAllowFallbacks(e.currentTarget.checked)}
                      disabled={!only.length}
                    />
                    <Switch
                      label="Solo proveedores que soportan todo lo que pedimos"
                      checked={requireParameters}
                      onChange={(e) => setRequireParameters(e.currentTarget.checked)}
                      disabled={!only.length}
                    />
                  </Group>
                  <Text size="xs" c="dimmed">
                    Se aplican cuando fijás al menos un proveedor.
                  </Text>
                  {providerQuery.isError && (
                    <Text size="xs" c="dimmed">
                      No se pudo leer el catálogo de proveedores de OpenRouter: escribí el tag a mano.
                    </Text>
                  )}
                </Stack>
              )}
            </>
          )}
          <Group gap="xl">
            <Switch
              label="Predeterminado"
              description={
                fixedDefault
                  ? 'Es el predeterminado. Marcá otro del mismo tipo para cambiarlo: no se desmarca ni se deshabilita.'
                  : canDefault
                    ? embedding
                      ? 'Lo usa la búsqueda de la base de conocimiento de todos los clientes.'
                      : 'Contesta cuando el agente no elige modelo y es el respaldo de todos.'
                    : embedding
                      ? 'Tiene que estar en un servidor habilitado.'
                      : 'Tiene que estar en un servidor OpenAI compatible, no restringido y habilitado.'
              }
              checked={isDefault}
              disabled={fixedDefault || !canDefault}
              onChange={(e) => setIsDefault(e.currentTarget.checked)}
            />
            <Switch
              label="Habilitado"
              description="Deshabilitado no se lista ni se puede elegir."
              checked={enabled}
              disabled={fixedDefault}
              onChange={(e) => setEnabled(e.currentTarget.checked)}
            />
          </Group>
          {editing && !embedding && !!model.used_by && (
            <Alert color="blue" variant="light" icon={<IconInfoCircle size={18} />}>
              {model.used_by === 1 ? 'Un agente lo usa' : `${model.used_by} agentes lo usan`}: el cambio rige en el
              turno siguiente al refresco del catálogo (hasta 30 s).
            </Alert>
          )}
          {editing && embedding && (
            <Text size="xs" c="dimmed">
              {fixedDefault
                ? 'Si cambiás el modelo o el servidor de este predeterminado, se recalcula la base de conocimiento de todos los clientes.'
                : 'Si lo marcás como predeterminado, se recalcula la base de conocimiento de todos los clientes.'}
            </Text>
          )}
          {!editing && (
            <Text size="xs" c="dimmed">
              {embedding ? (
                <>
                  Después de guardarlo, <b>Probar</b> embebe dos textos y muestra las dimensiones y el tiempo.
                </>
              ) : (
                <>
                  Después de guardarlo, <b>Probar</b> confirma que el modelo responde con salida JSON guiada, la
                  que necesita la extracción de datos.
                </>
              )}
            </Text>
          )}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancelar
            </Button>
            <Button
              type="submit"
              loading={preparing || create.isPending || update.isPending}
              disabled={!valid}
            >
              {editing ? 'Guardar cambios' : 'Crear modelo'}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
