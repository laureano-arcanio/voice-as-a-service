import {
  ActionIcon,
  Alert,
  Autocomplete,
  Button,
  Group,
  NumberInput,
  SegmentedControl,
  Select,
  Stack,
  Switch,
  TagsInput,
  Text,
  Tooltip,
} from '@mantine/core';
import { useMediaQuery } from '@mantine/hooks';
import { IconKey, IconPlus, IconShieldLock, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import { Link } from 'react-router';
import type { LlmConnection, LlmModel, LlmParamSpec, LlmProviderSpec } from '@/api/types';
import { confirmAction } from '@/components/confirm';
import {
  useAtentinaModels,
  useLlmConnections,
  useLlmModels as useProviderModels,
  useLlmParams,
  useOpenRouterProviders,
} from '@/features/llm/api';
import { connectionLabel, KIND_LABEL, LOCAL_LABEL } from '@/features/llm/labels';
import { defaultModel, modelDefaults, modelSpecs } from '@/features/llm/models';
import { confirmParamsChange } from './confirmParams';
import {
  blankProvider,
  blankStage,
  type Draft,
  type LlmDraft,
  type LlmStageDraft,
  MAX_LLM_STAGES,
  type ParamDraft,
} from './draft';
import { GenerationEditor } from './GenerationEditor';

const LOCAL = 'local';
const ATENTINA = 'atentina';
const BYOK = 'byok';
const ATENTINA_PREFIX = 'atentina:';
const GAP = 3; // turnos de diferencia que propone una etapa nueva

const providerName = (kind: string, providers: LlmProviderSpec[]) =>
  kind === 'vllm' ? LOCAL_LABEL : (providers.find((p) => p.kind === kind)?.label ?? kind);

const paramsOf = (kind: string, providers: LlmProviderSpec[]) =>
  providers.find((p) => p.kind === kind)?.params ?? [];

/** Quién contesta un tramo: un modelo de Atentina (el default si no hay slug) o una conexión del cliente. */
type Source =
  | { type: 'model'; model: LlmModel | undefined }
  | { type: 'connection'; connection: LlmConnection | undefined; kind: string };

function sourceOf(
  stage: Pick<LlmStageDraft, 'connection' | 'model'>,
  connections: LlmConnection[],
  models: LlmModel[],
): Source {
  if (stage.connection !== null) {
    const connection = connections.find((c) => c.id === stage.connection);
    return { type: 'connection', connection, kind: connection?.kind ?? 'vllm' };
  }
  const slug = stage.model.trim() || defaultModel(models)?.slug || '';
  return { type: 'model', model: models.find((m) => m.slug === slug) };
}

/** Los parámetros que se muestran para la fuente, del catálogo de la UI. */
function specsOf(
  source: Source,
  providers: LlmProviderSpec[],
  allSpecs: Map<string, LlmParamSpec>,
): LlmParamSpec[] {
  if (source.type === 'model') {
    return source.model ? modelSpecs(source.model, allSpecs) : paramsOf('vllm', providers);
  }
  return paramsOf(source.kind, providers);
}

/** Lo que rige si no se cambia nada: los defaults del modelo o los del proveedor de la conexión. */
function baseDefaultsOf(source: Source, local: Record<string, unknown>): Record<string, unknown> {
  if (source.type === 'model') return source.model ? modelDefaults(source.model) : local;
  return source.kind === 'vllm' ? local : {};
}

function sourceName(source: Source, providers: LlmProviderSpec[]): string {
  if (source.type === 'model') return source.model?.label ?? LOCAL_LABEL;
  return source.connection ? providerName(source.kind, providers) : 'un proveedor externo';
}

/** Defaults efectivos: los del nivel de abajo pisados por los cambios de este. */
const withRows = (base: Record<string, unknown>, rows: ParamDraft[]) => ({
  ...base,
  ...Object.fromEntries(rows.map((r) => [r.name, r.value])),
});

function StageRow({
  index,
  stage,
  clientId,
  connections,
  models,
  providers,
  allSpecs,
  local,
  generation,
  unlocked,
  onUnlock,
  onChange,
  onRemove,
}: {
  index: number;
  stage: LlmStageDraft;
  clientId: string;
  connections: LlmConnection[];
  models: LlmModel[];
  providers: LlmProviderSpec[];
  allSpecs: Map<string, LlmParamSpec>;
  /** Los defaults del LLM local (GET /llm/params). */
  local: Record<string, unknown>;
  /** La generación del agente: rige en todas las etapas. */
  generation: ParamDraft[];
  unlocked: boolean;
  onUnlock: () => void;
  onChange: (patch: Partial<LlmStageDraft>) => void;
  onRemove: (() => void) | null;
}) {
  const source = sourceOf(stage, connections, models);
  const external = source.type === 'connection' && !!source.connection;
  const known = source.type === 'connection' ? source.connection : undefined;
  const providerModels = useProviderModels(clientId, known ? known.id : null);
  const kind = source.type === 'connection' ? source.kind : 'vllm';
  // Catalogo de proveedores del modelo de esta etapa; sin modelo o sin conexion openrouter no se pide.
  const openrouter = external && kind === 'openrouter';
  const providerQuery = useOpenRouterProviders(openrouter ? stage.model.trim() : '');
  const catalog = providerQuery.data;

  const options = [
    ...(models.length
      ? models.map((m) => ({
          value: m.is_default ? LOCAL : `${ATENTINA_PREFIX}${m.slug}`,
          label: m.is_default ? `${m.label} (predeterminado)` : m.label,
        }))
      : [{ value: LOCAL, label: LOCAL_LABEL }]),
    ...connections.map((c) => ({ value: c.id, label: connectionLabel(c) })),
    // Una conexion dada de baja sigue en la definicion: se ve y se puede cambiar.
    ...(stage.connection !== null && !known
      ? [{ value: stage.connection, label: 'Conexión dada de baja', disabled: true }]
      : []),
    // Un modelo que el cliente ya no tiene (deshabilitado o sin habilitación) sigue en la definición.
    ...(stage.connection === null &&
    stage.model.trim() &&
    !models.some((m) => m.slug === stage.model.trim())
      ? [{ value: `${ATENTINA_PREFIX}${stage.model.trim()}`, label: 'Modelo no disponible', disabled: true }]
      : []),
  ];
  const value =
    stage.connection ?? (stage.model.trim() ? `${ATENTINA_PREFIX}${stage.model.trim()}` : LOCAL);

  const pick = (picked: string | null) => {
    if (!picked) return;
    if (picked === LOCAL) return onChange({ connection: null, model: '', provider: blankProvider() });
    if (picked.startsWith(ATENTINA_PREFIX))
      return onChange({
        connection: null,
        model: picked.slice(ATENTINA_PREFIX.length),
        provider: blankProvider(),
      });
    const c = connections.find((x) => x.id === picked);
    onChange({
      connection: picked,
      // Un slug de Atentina no sirve como modelo del proveedor: se propone el default de la conexión.
      model: stage.connection === picked ? stage.model : (c?.default_model ?? ''),
      // El enrutado por proveedores es solo de OpenRouter: al cambiar de conexion no se arrastra.
      ...(c?.kind !== 'openrouter' ? { provider: blankProvider() } : {}),
    });
  };

  const specs = specsOf(source, providers, allSpecs);
  const defaults = withRows(baseDefaultsOf(source, local), generation);

  return (
    <div className="def-item" style={{ padding: 'var(--mantine-spacing-sm)' }}>
      <Stack gap="xs">
        <Group justify="space-between" gap="sm">
          <Text size="sm" fw={600}>
            Etapa {index + 1}
          </Text>
          {onRemove && (
            <Tooltip label="Quitar etapa" withArrow>
              <ActionIcon color="red" variant="subtle" aria-label="Quitar etapa" onClick={onRemove}>
                <IconTrash size={18} />
              </ActionIcon>
            </Tooltip>
          )}
        </Group>
        <Group align="flex-end" wrap="wrap" gap="sm">
          <NumberInput
            label="Desde el turno"
            value={stage.fromTurn}
            onChange={(v) => onChange({ fromTurn: typeof v === 'number' ? Math.max(1, Math.floor(v)) : 1 })}
            min={1}
            step={1}
            allowDecimal={false}
            disabled={index === 0}
            w={170}
          />
          <Select
            label="Contesta"
            data={options}
            value={value}
            onChange={pick}
            allowDeselect={false}
            style={{ flex: '1 1 220px' }}
          />
          {external && (
            <Autocomplete
              label="Modelo del proveedor"
              placeholder={known?.default_model || 'nombre del modelo'}
              data={providerModels.data ?? []}
              value={stage.model}
              onChange={(model) => onChange({ model })}
              limit={50}
              style={{ flex: '1 1 220px' }}
            />
          )}
        </Group>
        {external && providerModels.isError && (
          <Text size="xs" c="dimmed">
            No se pudo leer la lista de modelos del proveedor: escribí el nombre a mano.
          </Text>
        )}
        {source.type === 'model' && stage.model.trim() && !source.model && (
          <Text size="xs" c="orange.8">
            Este modelo no está disponible para el cliente: en el turno contesta el default de Atentina.
          </Text>
        )}
        {openrouter && (
          <Stack gap={4}>
            <TagsInput
              label="Proveedores de OpenRouter"
              description="Qué proveedores pueden atender esta etapa. Sin tags, elige OpenRouter."
              placeholder="p. ej. nebius/fp4"
              data={catalog?.map((p) => p.tag) ?? []}
              value={stage.provider.only}
              onChange={(only) => onChange({ provider: { ...stage.provider, only } })}
              maxTags={10}
              clearable
            />
            <Group gap="lg" wrap="wrap">
              <Switch
                label="Permitir otros proveedores"
                checked={stage.provider.allowFallbacks}
                onChange={(e) =>
                  onChange({ provider: { ...stage.provider, allowFallbacks: e.currentTarget.checked } })
                }
                disabled={!stage.provider.only.length}
              />
              <Switch
                label="Solo proveedores que soportan todo lo que pedimos"
                checked={stage.provider.requireParameters}
                onChange={(e) =>
                  onChange({
                    provider: { ...stage.provider, requireParameters: e.currentTarget.checked },
                  })
                }
                disabled={!stage.provider.only.length}
              />
            </Group>
            {!stage.provider.only.length && (
              <Text size="xs" c="dimmed">
                Se aplican cuando fijás al menos un proveedor.
              </Text>
            )}
            {providerQuery.isError && (
              <Text size="xs" c="dimmed">
                No se pudo leer el catálogo de proveedores de OpenRouter: escribí el tag a mano.
              </Text>
            )}
            {catalog?.length === 0 && stage.provider.only.length > 0 && (
              <Text size="xs" c="dimmed">
                Este modelo no listó proveedores: los tags no se pudieron verificar.
              </Text>
            )}
            {/* Soporte por tag segun el catalogo: rojo si le falta lo que pide la plataforma;
                suave si no aparece (texto libre o modelo cambiado, no bloquea el guardado). */}
            {catalog &&
              catalog.length > 0 &&
              stage.provider.only.map((tag) => {
                const row = catalog.find((p) => p.tag === tag);
                if (!row)
                  return (
                    <Text key={tag} size="xs" c="dimmed">
                      {tag}: no apareció en el catálogo de este modelo; no se pudo verificar.
                    </Text>
                  );
                const missing = [
                  ...(!row.supports_json_schema ? ['salida JSON guiada (json_schema)'] : []),
                  ...(!row.supports_tools ? ['herramientas (tools)'] : []),
                ];
                return missing.length ? (
                  <Text key={tag} size="xs" c="red">
                    {tag} ({row.provider_name}) no soporta {missing.join(' ni ')}.
                  </Text>
                ) : null;
              })}
          </Stack>
        )}
        <GenerationEditor
          rows={stage.generation}
          specs={specs}
          allSpecs={allSpecs}
          defaults={defaults}
          unlocked={unlocked}
          onUnlock={onUnlock}
          onChange={(next) => onChange({ generation: next })}
          label="Parámetros de esta etapa"
          notApplies={`No lo usa ${sourceName(source, providers)}: se descarta.`}
        />
      </Stack>
    </div>
  );
}

/** Que modelo contesta: los de Atentina (el default es el de la plataforma) o, con claves propias (BYOK), un
 * proveedor por etapa de la conversacion; y con que parametros de generacion (app/llm/params.py). */
export function LlmSection({
  draft,
  update,
  clientId,
}: {
  draft: Draft;
  update: (fn: (d: Draft) => Draft) => void;
  clientId: string;
}) {
  const narrow = useMediaQuery('(max-width: 36em)');
  const list = useLlmConnections(clientId);
  const catalog = useLlmParams();
  const atentina = useAtentinaModels();
  const connections = list.data ?? [];
  const models = atentina.data ?? [];
  const providers = catalog.data?.providers ?? [];
  const allSpecs = new Map(providers.flatMap((p) => p.params).map((s) => [s.name, s]));
  const connectionsLink = '/models';

  const byok = draft.llm !== null;
  const llm: LlmDraft = draft.llm ?? { stages: [blankStage(1)], fallbackLocal: true };
  const setLlm = (fn: (l: LlmDraft) => LlmDraft) => update((d) => ({ ...d, llm: fn(d.llm ?? llm) }));
  const patchStage = (key: string, patch: Partial<LlmStageDraft>) =>
    setLlm((l) => ({ ...l, stages: l.stages.map((st) => (st.key === key ? { ...st, ...patch } : st)) }));

  // Cambiar parametros se confirma una vez por edicion; si ya hay cambios, no se pregunta.
  const [unlocked, setUnlocked] = useState(
    () => draft.generation.length > 0 || (draft.llm?.stages.some((s) => s.generation.length > 0) ?? false),
  );
  const unlock = async () => {
    if (await confirmParamsChange()) setUnlocked(true);
  };

  // Los defaults del LLM local (su configuracion; lo que no aparece lo decide el servidor).
  const local: Record<string, unknown> = catalog.data?.local_defaults ?? {};
  const sources = llm.stages.map((st) => sourceOf(st, connections, models));
  // Los del agente rigen en todas las etapas: se muestran los de los modelos en uso y, si es uno solo, sus
  // defaults; con modelos distintos, sin default conocido.
  const globalSpecs = [
    ...new Map(sources.flatMap((s) => specsOf(s, providers, allSpecs)).map((s) => [s.name, s])).values(),
  ];
  const identity = (st: LlmStageDraft) =>
    st.connection !== null
      ? `c:${st.connection}`
      : `m:${st.model.trim() || defaultModel(models)?.slug || ''}`;
  const sameSource = llm.stages.every((st) => identity(st) === identity(llm.stages[0]!));
  const globalDefaults = sameSource ? baseDefaultsOf(sources[0]!, local) : {};

  const setMode = async (mode: string) => {
    if (mode === BYOK) {
      // Con conexiones, la primera; sin ellas, el default de Atentina y se elige en cada etapa.
      const first = connections[0];
      update((d) => ({
        ...d,
        llm: {
          stages: [
            first
              ? { ...blankStage(1), connection: first.id, model: first.default_model ?? '' }
              : blankStage(1),
          ],
          fallbackLocal: true,
        },
      }));
      return;
    }
    const ok = await confirmAction({
      title: `¿Volver a ${LOCAL_LABEL}?`,
      message:
        'Se quitan las etapas y sus parámetros: toda la conversación la contesta el modelo de Atentina.',
      confirmLabel: 'Volver',
    });
    if (ok) update((d) => ({ ...d, llm: null }));
  };

  const noKeys = list.isSuccess && connections.length === 0;
  const external = byok ? llm.stages.filter((st) => st.connection !== null) : [];
  const last = llm.stages[llm.stages.length - 1]!;
  const where = (st: LlmStageDraft) => {
    const source = sourceOf(st, connections, models);
    if (source.type === 'connection')
      return `${source.connection ? KIND_LABEL[source.connection.kind] : 'un proveedor externo'}${st.model ? ` (${st.model})` : ''}`;
    return `el modelo de Atentina${source.model ? ` (${source.model.label})` : ''}`;
  };
  const lastName = () => {
    const source = sourceOf(last, connections, models);
    if (source.type === 'connection')
      return source.connection ? sourceName(source, providers) : 'un proveedor externo';
    return source.model && !source.model.is_default ? source.model.label : LOCAL_LABEL;
  };

  return (
    <Stack gap="md">
      <Stack gap={6}>
        <SegmentedControl
          value={byok ? BYOK : ATENTINA}
          onChange={setMode}
          data={[
            { value: ATENTINA, label: `Modelo ${LOCAL_LABEL}` },
            {
              value: BYOK,
              label: 'Un modelo por etapa',
              disabled: !byok && connections.length === 0 && models.length <= 1,
            },
          ]}
          fullWidth
          orientation={narrow ? 'vertical' : 'horizontal'}
          aria-label="Modelo"
        />
        <Text size="xs" c="dimmed">
          {byok
            ? 'Cada etapa es un tramo de la conversación con su modelo: los de Atentina o tus proveedores (BYOK).'
            : 'El modelo de Atentina, en nuestros servidores: la conversación no sale de Atentina. Es el recomendado.'}
        </Text>
      </Stack>

      {!byok && noKeys && (
        <Alert color="blue" variant="light" icon={<IconKey size={18} />} title="¿Querés usar otro modelo?">
          <Stack gap="xs" align="flex-start">
            <Text size="sm">
              Cargá la clave de tu proveedor (OpenAI, Anthropic, OpenRouter u otro compatible) en Modelos.
              Después vas a poder elegir qué modelo contesta cada etapa de la conversación.
            </Text>
            <Button component={Link} to={connectionsLink} size="xs" variant="light">
              Cargar una clave
            </Button>
          </Stack>
        </Alert>
      )}

      {/* Con etapas, los parametros van en cada una; los del agente se ven solo si ya hay (rigen en todas). */}
      {(!byok || draft.generation.length > 0) && (
        <GenerationEditor
          rows={draft.generation}
          specs={globalSpecs}
          allSpecs={allSpecs}
          defaults={globalDefaults}
          unlocked={unlocked}
          onUnlock={unlock}
          onChange={(generation) => update((d) => ({ ...d, generation }))}
          label={byok ? 'Configurar parámetros para todas las etapas' : 'Configurar parámetros del modelo'}
          notApplies="No lo usa ningún modelo de este agente: se descarta."
        />
      )}

      {byok && (
        <Stack gap="sm">
          <Text size="xs" c="dimmed">
            El turno es el mensaje número N de la persona: la apertura del agente no cuenta. Ejemplo:
            Anthropic del turno 1 al 3 y {LOCAL_LABEL} desde el 4. Hasta {MAX_LLM_STAGES} etapas.
          </Text>
          {llm.stages.map((st, i) => (
            <StageRow
              key={st.key}
              index={i}
              stage={st}
              clientId={clientId}
              connections={connections}
              models={models}
              providers={providers}
              allSpecs={allSpecs}
              local={local}
              generation={draft.generation}
              unlocked={unlocked}
              onUnlock={unlock}
              onChange={(patch) => patchStage(st.key, patch)}
              onRemove={
                i === 0
                  ? null
                  : () => setLlm((l) => ({ ...l, stages: l.stages.filter((x) => x.key !== st.key) }))
              }
            />
          ))}
          <Button
            variant="default"
            size="xs"
            w="fit-content"
            leftSection={<IconPlus size={16} />}
            disabled={llm.stages.length >= MAX_LLM_STAGES}
            onClick={() =>
              setLlm((l) => ({
                ...l,
                stages: [...l.stages, blankStage(Math.max(...l.stages.map((s) => s.fromTurn)) + GAP)],
              }))
            }
          >
            Agregar etapa
          </Button>
        </Stack>
      )}

      {external.length > 0 && (
        <>
          <Switch
            label={`Usar ${LOCAL_LABEL} si el proveedor falla`}
            description="Con esto apagado, un error del proveedor corta el turno."
            checked={llm.fallbackLocal}
            onChange={(e) => {
              const fallbackLocal = e.currentTarget.checked;
              setLlm((l) => ({ ...l, fallbackLocal }));
            }}
          />
          <Alert
            color="yellow"
            icon={<IconShieldLock size={18} />}
            title="Las conversaciones salen de Atentina"
          >
            {external.map((st) => (
              <div key={st.key}>
                Desde el turno {st.fromTurn}, este agente manda la conversación a {where(st)}.
              </div>
            ))}
            {last.connection === null && llm.stages.length > 1 && (
              <div>
                Desde el turno {last.fromTurn} vuelve a {lastName()}.
              </div>
            )}
          </Alert>
        </>
      )}
    </Stack>
  );
}
