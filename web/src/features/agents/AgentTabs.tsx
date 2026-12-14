import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Modal,
  SegmentedControl,
  Stack,
  Tabs,
  Text,
} from '@mantine/core';
import { useDebouncedValue, useDisclosure, useWindowEvent } from '@mantine/hooks';
import {
  IconAlertCircle,
  IconCpu,
  IconDeviceFloppy,
  IconEye,
  IconFileText,
  IconFlask,
  IconHistory,
  IconLink,
  IconListDetails,
  IconMessage,
  IconMessageChatbot,
  IconMicrophone,
  IconPlayerPlay,
  IconTool,
} from '@tabler/icons-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ComponentType } from 'react';
import { useEffect, useState } from 'react';
import { useBlocker, useNavigate, useParams } from 'react-router';
import { ApiError, errorMessage, type FieldError } from '@/api/errors';
import type { AgentDetail, Definition } from '@/api/types';
import { confirmAction } from '@/components/confirm';
import { QueryState } from '@/components/QueryState';
import { notifyError, notifyInfo, notifySuccess } from '@/lib/notify';
import { ModelToolsList, ProtocolList, type ModelChannel } from '@/components/ModelInputs';
import { usePromptPreview, useSaveDefinition, validateDefinition } from './api';
import { CompareModal } from '@/features/agent-tests/CompareModal';
import { TestsTab } from '@/features/agent-tests/TestsTab';
import {
  caseResults,
  isRunInProgress,
  testKeys,
  useCreateRun,
  useLatestRun,
  useTestCases,
  useTestRun,
  worsening,
} from '@/features/agent-tests/api';
import { AgentTestPanel } from './AgentTestPanel';
import { CallLinkTab } from './CallLinkTab';
import { DefinitionForm } from './DefinitionForm';
import { ErrorList } from './ErrorList';
import { type LlmWarning, LlmWarnings } from './LlmWarnings';
import {
  type Draft,
  errorTarget,
  fromDraft,
  keepKeys,
  type Part,
  PARTS,
  pathLabel,
  SECTION_PART,
  sectionId,
  stableJson,
  toDraft,
} from './draft';
import { type Tab, TABS, tabFromPath } from './tabs';
import { VersionsTab } from './VersionsTab';
import { WebChatTab } from './WebChatTab';

const TAB_META: Record<Tab, { label: string; icon: ComponentType<{ size?: number }> }> = {
  prompt: { label: 'Prompt', icon: IconMessage },
  datos: { label: 'Análisis', icon: IconListDetails },
  herramientas: { label: 'Herramientas', icon: IconTool },
  voz: { label: 'Voz y canales', icon: IconMicrophone },
  modelo: { label: 'Modelo', icon: IconCpu },
  versiones: { label: 'Versiones', icon: IconHistory },
  evals: { label: 'Evals', icon: IconFlask },
  probar: { label: 'Probar', icon: IconPlayerPlay },
  link: { label: 'Link para llamar', icon: IconLink },
  chatweb: { label: 'Chat web', icon: IconMessageChatbot },
};
const isPart = (t: Tab): t is Part => (PARTS as string[]).includes(t);

/** La definicion como la deja el formulario: para comparar sin importar el formato. */
const canonical = (d: Definition) => stableJson(fromDraft(toDraft(d)));

function toFieldErrors(errors: Record<string, unknown>[] | undefined): FieldError[] {
  return (errors ?? []).map((e) => ({ path: String(e.path ?? ''), message: String(e.message ?? '') }));
}

function toLlmWarnings(warnings: Record<string, unknown>[] | undefined): LlmWarning[] {
  return (warnings ?? []).map((w) => ({
    path: String(w.path ?? ''),
    code: String(w.code ?? ''),
    message: String(w.message ?? ''),
  }));
}

/** Aviso al salir con cambios sin guardar (navegacion interna y cierre de pestaña). Las pestañas del
 * mismo agente son paths: cambiar de pestaña conserva el borrador y no pregunta. */
function UnsavedGuard({ dirty, agentId }: { dirty: boolean; agentId: string }) {
  const base = `/agents/${agentId}`;
  const blocker = useBlocker(
    ({ nextLocation }) =>
      dirty && nextLocation.pathname !== base && !nextLocation.pathname.startsWith(`${base}/`),
  );
  useWindowEvent('beforeunload', (e) => {
    if (dirty) e.preventDefault();
  });
  return (
    <Modal opened={blocker.state === 'blocked'} onClose={() => blocker.reset?.()} title="Cambios sin guardar">
      <Text size="sm">La definición tiene cambios sin guardar. Si salís, se pierden.</Text>
      <Group justify="flex-end" mt="md">
        <Button variant="default" onClick={() => blocker.reset?.()}>
          Seguir editando
        </Button>
        <Button color="red" onClick={() => blocker.proceed?.()}>
          Salir sin guardar
        </Button>
      </Group>
    </Modal>
  );
}

/** Lo que recibe el modelo con la definición en edición (sin guardarla): prompt, herramientas y protocolo. */
function PromptModal({
  agentId,
  definition,
  opened,
  onClose,
}: {
  agentId: string;
  definition: Definition;
  opened: boolean;
  onClose: () => void;
}) {
  const [channel, setChannel] = useState<ModelChannel>('voice');
  const query = usePromptPreview(definition, channel, agentId, opened);
  return (
    <Modal opened={opened} onClose={onClose} title="Lo que recibe el modelo" size="xl">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          Así lo ve el modelo con los cambios sin guardar. Las variables se completan al empezar cada conversación.
        </Text>
        <SegmentedControl
          w="fit-content"
          data={[
            { value: 'voice', label: 'Llamada' },
            { value: 'whatsapp', label: 'WhatsApp' },
            { value: 'webchat', label: 'Chat web' },
          ]}
          value={channel}
          onChange={(v) => setChannel(v as ModelChannel)}
        />
        <QueryState query={query}>
          {(p) => (
            <Stack gap="md">
              <Stack gap="xs">
                <Text size="sm" fw={600}>
                  Prompt de sistema{' '}
                  {definition.external ? (
                    <Text span size="xs" c="dimmed" fw={400}>
                      · tu propio agente: el prompt de sistema opcional que va antes de la conversación
                    </Text>
                  ) : null}
                </Text>
                <pre className="code">{p.system}</pre>
              </Stack>
              <Stack gap="xs">
                <Text size="sm" fw={600}>
                  Herramientas
                </Text>
                <ModelToolsList tools={p.tools ?? []} />
              </Stack>
              <ProtocolList channel={channel} />
            </Stack>
          )}
        </QueryState>
      </Stack>
    </Modal>
  );
}

export function AgentTabs({ agent }: { agent: AgentDetail }) {
  const { '*': sub } = useParams();
  const navigate = useNavigate();
  const tab = tabFromPath(sub);
  const baseline = canonical(agent.definition);
  const [base, setBase] = useState(baseline);
  const [draft, setDraft] = useState<Draft>(() => toDraft(agent.definition));
  const [opened, setOpened] = useState<Set<string>>(() => new Set());
  const [promptOpen, prompt] = useDisclosure(false);
  const save = useSaveDefinition(agent.id);
  // Evals del agente: el aviso al guardar y la comparacion de los cambios sin guardar (T6).
  const cases = useTestCases(agent.id);
  const hasCases = (cases.data?.length ?? 0) > 0;
  const createRun = useCreateRun(agent.id);
  const qc = useQueryClient();
  const latest = useLatestRun(agent.id);
  const [compareRunId, setCompareRunId] = useState<string | null>(null);
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareKey, setCompareKey] = useState<string | null>(null);
  const compareRun = useTestRun(agent.id, compareRunId);
  // La última corrida de este agente trae la variante de los cambios sin guardar: se puede reabrir la comparación.
  const latestHasDraft = (latest.data?.variants ?? []).some((v) => v.key === 'borrador');
  // Volver a Evals muestra las corridas nuevas aunque se hayan lanzado por API o MCP (las pestañas quedan montadas).
  useEffect(() => {
    if (tab === 'evals') void qc.invalidateQueries({ queryKey: testKeys.runs(agent.id) });
  }, [tab, agent.id, qc]);

  // La definicion en edicion que arma el formulario.
  const current: Definition = fromDraft(draft);
  const currentKey = canonical(current);
  const dirty = currentKey !== base;
  const compared = compareRun.data?.status === 'done' && compareKey === currentKey;
  const compareResults = caseResults(compareRun.data);

  // Llego una version nueva (guardado, restauracion u otra sesion): si no hay cambios, se muestra.
  if (baseline !== base) {
    setBase(baseline);
    if (!dirty) setDraft(toDraft(agent.definition));
  }

  const [debounced] = useDebouncedValue(JSON.stringify(current), 500);
  const validation = useQuery({
    queryKey: ['agents', 'validate', agent.id, debounced],
    queryFn: ({ signal }) => validateDefinition(JSON.parse(debounced) as Definition, signal),
    staleTime: Infinity,
    gcTime: 30_000,
  });
  const stale = JSON.stringify(current) !== debounced || validation.isFetching;
  const errors = validation.data?.valid === false ? toFieldErrors(validation.data.errors) : [];
  // Avisos del modelo (no bloquean): solo se muestran si son de la definicion que se esta viendo.
  const warnings = stale ? [] : toLlmWarnings(validation.data?.warnings);
  const saveErrors = save.error instanceof ApiError ? save.error.errors : [];

  const update = (fn: (d: Draft) => Draft) => setDraft(fn);
  const toggle = (key: string, open?: boolean) =>
    setOpened((prev) => {
      const next = new Set(prev);
      if (open ?? !next.has(key)) next.add(key);
      else next.delete(key);
      return next;
    });

  // Cambiar de pestaña conserva el borrador; la vista y la corrida abierta de Evals son de esa pestaña.
  const goTo = (next: Tab) => {
    if (next === tab) return;
    void navigate(next === 'prompt' ? `/agents/${agent.id}` : `/agents/${agent.id}/${next}`, {
      replace: true,
    });
  };

  // Lleva al campo de un error: a la pestaña y la seccion.
  const reveal = (path: string) => {
    const target = errorTarget(draft, path);
    if (!target) return;
    let id: string;
    if (target.section === 'dato') {
      toggle(target.key, true);
      id = sectionId(`${target.section}-${target.key}`);
    } else id = sectionId(target.section);
    const part = SECTION_PART[target.section];
    if (part && part !== tab) goTo(part);
    // Despues de cambiar de pestaña y desplegar el bloque.
    setTimeout(
      () => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' }),
      220,
    );
  };

  const runTests = () => {
    createRun.mutate(
      { repetitions: 5, definition: current },
      {
        onSuccess: (run) => {
          setCompareRunId(run.id);
          setCompareOpen(true);
          setCompareKey(currentKey);
        },
        onError: (e) => {
          if (!isRunInProgress(e)) return notifyError(e, 'No se pudo correr');
          // Ya hay una en curso: se muestra en Evals. El borrador sigue en el estado (cambiar de pestaña no lo pierde).
          void qc.invalidateQueries({ queryKey: testKeys.runs(agent.id) });
          notifyInfo('Ya hay una corrida de evals en curso: seguí su avance en Evals.');
          goTo('evals');
        },
      },
    );
  };

  const openComparison = () => {
    const id = compareRunId ?? latest.data?.id ?? null;
    if (!id) return;
    setCompareRunId(id);
    setCompareOpen(true);
  };

  const doSave = async () => {
    if (warnings.length) {
      const ok = await confirmAction({
        title: 'Avisos del modelo de lenguaje',
        message: 'La definición tiene avisos del modelo de lenguaje. Podés guardar igual o revisarlos antes.',
        confirmLabel: 'Guardar igual',
        cancelLabel: 'Revisar',
      });
      if (!ok) {
        reveal(warnings[0].path);
        return;
      }
    }
    if (hasCases && !compared) {
      const ok = await confirmAction({
        title: 'No se corrieron los evals de este cambio',
        message: 'Podés guardar igual o correr los evals antes de publicar. Nunca impide guardar.',
        confirmLabel: 'Guardar igual',
        cancelLabel: 'Correr evals',
      });
      if (!ok) {
        runTests();
        return;
      }
    } else if (hasCases && compared && worsening(compareResults).length > 0) {
      const names = worsening(compareResults).map((c) => c.name);
      const ok = await confirmAction({
        title: 'Hay casos que empeoran',
        message: (
          <Stack gap={4}>
            <Text size="sm">Con este cambio, estos casos rinden menos que la versión publicada:</Text>
            <Text size="sm" fw={600}>
              {names.join(', ')}
            </Text>
            <Anchor href={`/agents/${agent.id}/evals`} size="sm">
              Ver los evals
            </Anchor>
          </Stack>
        ),
        confirmLabel: 'Guardar igual',
      });
      if (!ok) return;
    }
    const prevVersion = agent.version;
    save.mutate(current, {
      onSuccess: (saved) => {
        const savedKey = canonical(saved.definition);
        setBase(savedKey);
        setDraft((d) => {
          // id y version los fija el servidor; las filas abiertas conservan su clave.
          const next = keepKeys(d, toDraft(saved.definition));
          return stableJson(fromDraft(next)) === savedKey ? next : toDraft(saved.definition);
        });
        if (saved.version === prevVersion)
          notifySuccess('La definición es igual a la vigente.', 'Sin cambios');
        else notifySuccess(`Versión ${saved.version} guardada.`);
      },
      onError: (e) => notifyError(e, 'No se pudo guardar'),
    });
  };

  const discard = async () => {
    if (
      await confirmAction({
        title: 'Descartar cambios',
        message: 'Volvés a la versión guardada.',
        danger: true,
        confirmLabel: 'Descartar',
      })
    ) {
      setDraft(toDraft(agent.definition));
    }
  };

  const label = (path: string) => pathLabel(draft, path);

  return (
    <Tabs value={tab} onChange={(v) => v && goTo(v as Tab)} keepMounted>
      <UnsavedGuard dirty={dirty} agentId={agent.id} />
      <PromptModal agentId={agent.id} definition={current} opened={promptOpen} onClose={prompt.close} />
      <Tabs.List mb="md">
        {TABS.map((t) => {
          const Icon = TAB_META[t].icon;
          return (
            <Tabs.Tab key={t} value={t} leftSection={<Icon size={16} />}>
              {TAB_META[t].label}
            </Tabs.Tab>
          );
        })}
      </Tabs.List>

      {isPart(tab) && (
        <Stack gap="md">
          <Card py="sm" className="def-toolbar">
            <Group justify="space-between" wrap="wrap" gap="sm">
              <Group gap="xs">
                <Text span c="dimmed" className="mono">
                  {`${agent.slug} · v${agent.version}`}
                </Text>
                {dirty && <Badge color="yellow">Cambios sin guardar</Badge>}
                {stale ? (
                  <Badge color="gray">Validando…</Badge>
                ) : errors.length ? (
                  <Badge color="red">{errors.length === 1 ? '1 error' : `${errors.length} errores`}</Badge>
                ) : validation.data?.valid ? (
                  <Badge color="green">Válida</Badge>
                ) : null}
              </Group>
              <Group gap="xs">
                <Button
                  variant="default"
                  size="xs"
                  leftSection={<IconFileText size={16} />}
                  onClick={prompt.open}
                >
                  Ver prompt
                </Button>
                <Button variant="default" size="xs" onClick={() => void discard()} disabled={!dirty}>
                  Descartar
                </Button>
                {hasCases && (
                  <Button
                    variant="default"
                    size="xs"
                    leftSection={<IconFlask size={16} />}
                    onClick={runTests}
                    loading={createRun.isPending}
                  >
                    Correr evals
                  </Button>
                )}
                {(compareRunId || latestHasDraft) && (
                  <Button
                    variant="default"
                    size="xs"
                    leftSection={<IconEye size={16} />}
                    onClick={openComparison}
                  >
                    Ver comparación
                  </Button>
                )}
                <Button
                  size="xs"
                  leftSection={<IconDeviceFloppy size={16} />}
                  onClick={() => void doSave()}
                  loading={save.isPending}
                  disabled={!dirty}
                >
                  Guardar versión nueva
                </Button>
              </Group>
            </Group>
          </Card>

          {validation.isError && (
            <Alert color="red" icon={<IconAlertCircle size={18} />}>
              No se pudo validar: {errorMessage(validation.error)}
            </Alert>
          )}
          {errors.length > 0 && !stale && (
            <Alert color="red" icon={<IconAlertCircle size={18} />} title="La definición no es válida">
              <ErrorList errors={errors} label={label} onPick={reveal} />
            </Alert>
          )}
          <LlmWarnings warnings={warnings} label={label} onPick={reveal} />
          {saveErrors.length > 0 && (
            <Alert color="red" title="No se guardó">
              <ErrorList errors={saveErrors} label={label} onPick={reveal} />
            </Alert>
          )}

          <DefinitionForm
            part={tab}
            draft={draft}
            update={update}
            opened={opened}
            toggle={toggle}
            voiceSeed={agent.id}
            clientId={agent.client_id}
            agentId={agent.id}
            errors={[...saveErrors, ...errors]}
          />
          <Text size="xs" c="dimmed">
            Guardar crea una versión nueva con lo de todas las pestañas; las llamadas en curso siguen con la
            suya.
          </Text>
        </Stack>
      )}

      <Tabs.Panel value="versiones">
        <VersionsTab agent={agent} />
      </Tabs.Panel>
      <Tabs.Panel value="evals">
        <TestsTab agent={agent} />
      </Tabs.Panel>
      <Tabs.Panel value="probar">
        <AgentTestPanel agent={agent} />
      </Tabs.Panel>
      <Tabs.Panel value="link">
        <CallLinkTab agent={agent} />
      </Tabs.Panel>
      <Tabs.Panel value="chatweb">
        <WebChatTab agent={agent} />
      </Tabs.Panel>
      <CompareModal
        agentId={agent.id}
        runId={compareRunId}
        opened={compareOpen}
        onClose={() => setCompareOpen(false)}
      />
    </Tabs>
  );
}
