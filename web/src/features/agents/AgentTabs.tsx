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
  Title,
} from '@mantine/core';
import { useDebouncedValue, useDisclosure, useWindowEvent } from '@mantine/hooks';
import {
  IconAlertCircle,
  IconCpu,
  IconDeviceFloppy,
  IconEye,
  IconFileCode,
  IconFileText,
  IconFlask,
  IconHistory,
  IconInfoCircle,
  IconLink,
  IconListDetails,
  IconMessage,
  IconMessageChatbot,
  IconMicrophone,
  IconPlayerPlay,
  IconTool,
} from '@tabler/icons-react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReactCodeMirrorRef } from '@uiw/react-codemirror';
import type { ComponentType } from 'react';
import { useEffect, useRef, useState } from 'react';
import { useBlocker, useSearchParams } from 'react-router';
import { ApiError, errorMessage, type FieldError } from '@/api/errors';
import type { AgentDetail, Definition } from '@/api/types';
import { confirmAction } from '@/components/confirm';
import { JsonEditor } from '@/components/JsonEditor';
import { QueryState } from '@/components/QueryState';
import { focusOffset } from '@/lib/editor';
import { notifyError, notifyInfo, notifySuccess } from '@/lib/notify';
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
import { findPathOffset, parseDefinition, toJsonText } from './definition';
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
import { VersionsTab } from './VersionsTab';
import { WebChatTab } from './WebChatTab';
import { WorkflowSummary } from './WorkflowSummary';

/** Las pestañas del agente. Las de edicion (PARTS y json) comparten un borrador y una barra de guardado. */
type Tab = 'resumen' | Part | 'json' | 'versiones' | 'pruebas' | 'probar' | 'link' | 'chatweb';
const TABS: Tab[] = ['resumen', ...PARTS, 'json', 'versiones', 'pruebas', 'probar', 'link', 'chatweb'];
const TAB_META: Record<Tab, { label: string; icon: ComponentType<{ size?: number }> }> = {
  resumen: { label: 'Resumen', icon: IconInfoCircle },
  conversacion: { label: 'Conversación', icon: IconMessage },
  datos: { label: 'Análisis', icon: IconListDetails },
  herramientas: { label: 'Herramientas', icon: IconTool },
  voz: { label: 'Voz y canales', icon: IconMicrophone },
  modelo: { label: 'Modelo', icon: IconCpu },
  json: { label: 'JSON', icon: IconFileCode },
  versiones: { label: 'Versiones', icon: IconHistory },
  pruebas: { label: 'Pruebas', icon: IconFlask },
  probar: { label: 'Probar', icon: IconPlayerPlay },
  link: { label: 'Link para llamar', icon: IconLink },
  chatweb: { label: 'Chat web', icon: IconMessageChatbot },
};
const isPart = (t: Tab): t is Part => (PARTS as string[]).includes(t);
const isEditing = (t: Tab) => isPart(t) || t === 'json';

/** `?tab=`: `definicion` (la pestaña única de antes) abre Conversación. */
function tabFromParams(params: URLSearchParams): Tab {
  const raw = params.get('tab') ?? 'resumen';
  const t = (raw === 'definicion' ? 'conversacion' : raw) as Tab;
  return TABS.includes(t) ? t : 'resumen';
}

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

/** Aviso al salir con cambios sin guardar (navegacion interna y cierre de pestaña). */
function UnsavedGuard({ dirty }: { dirty: boolean }) {
  const blocker = useBlocker(
    ({ currentLocation, nextLocation }) => dirty && currentLocation.pathname !== nextLocation.pathname,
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

/** El prompt que arma la plataforma con la definicion en edicion (sin guardarla). */
function PromptModal({
  definition,
  opened,
  onClose,
}: {
  definition: Definition | null;
  opened: boolean;
  onClose: () => void;
}) {
  const [channel, setChannel] = useState<'voice' | 'whatsapp'>('voice');
  const query = usePromptPreview(definition ?? {}, channel, opened && definition !== null);
  return (
    <Modal opened={opened} onClose={onClose} title="Prompt generado" size="xl">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          Así lo ve el modelo con los cambios sin guardar: el canal y el prompt de la definición. Las
          variables se completan al empezar cada conversación.
        </Text>
        <SegmentedControl
          w="fit-content"
          data={[
            { value: 'voice', label: 'Llamada' },
            { value: 'whatsapp', label: 'WhatsApp' },
          ]}
          value={channel}
          onChange={(v) => setChannel(v as 'voice' | 'whatsapp')}
        />
        {definition === null ? (
          <Alert color="red" icon={<IconAlertCircle size={18} />}>
            El JSON no es válido: corregilo para ver el prompt.
          </Alert>
        ) : (
          <QueryState query={query}>
            {(p) => (
              <Stack gap="sm">
                <Text size="sm" fw={600}>
                  Prompt de sistema{' '}
                  {definition?.external ? (
                    <Text span size="xs" c="dimmed" fw={400}>
                      · tu propio agente: el prompt de sistema opcional que va antes de la conversación
                    </Text>
                  ) : null}
                </Text>
                <pre className="code">{p.system}</pre>
              </Stack>
            )}
          </QueryState>
        )}
      </Stack>
    </Modal>
  );
}

export function AgentTabs({ agent }: { agent: AgentDetail }) {
  const [params, setParams] = useSearchParams();
  const tab = tabFromParams(params);
  const mode = tab === 'json' ? 'json' : 'form';
  const baseline = canonical(agent.definition);
  const [base, setBase] = useState(baseline);
  const [draft, setDraft] = useState<Draft>(() => toDraft(agent.definition));
  const [jsonText, setJsonText] = useState(() => toJsonText(agent.definition));
  const [opened, setOpened] = useState<Set<string>>(() => new Set());
  const [promptOpen, prompt] = useDisclosure(false);
  const editorRef = useRef<ReactCodeMirrorRef>(null);
  const save = useSaveDefinition(agent.id);
  // Pruebas del agente: el aviso al guardar y la comparacion de los cambios sin guardar (T6).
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
  // Volver a Pruebas muestra las corridas nuevas aunque se hayan lanzado por API o MCP (las pestañas quedan montadas).
  useEffect(() => {
    if (tab === 'pruebas') void qc.invalidateQueries({ queryKey: testKeys.runs(agent.id) });
  }, [tab, agent.id, qc]);

  // La definicion en edicion: la del formulario o la del JSON (null si no parsea).
  const parsedJson = mode === 'json' ? parseDefinition(jsonText) : null;
  const current: Definition | null =
    mode === 'form' ? fromDraft(draft) : parsedJson?.ok ? parsedJson.value : null;
  const currentKey = current ? canonical(current) : `json:${jsonText}`;
  const dirty = currentKey !== base;
  const compared = compareRun.data?.status === 'done' && compareKey === currentKey;
  const compareResults = caseResults(compareRun.data);

  // Llego una version nueva (guardado, restauracion u otra sesion): si no hay cambios, se muestra.
  if (baseline !== base) {
    setBase(baseline);
    if (!dirty) {
      setDraft(toDraft(agent.definition));
      setJsonText(toJsonText(agent.definition));
    }
  }

  const [debounced] = useDebouncedValue(current ? JSON.stringify(current) : null, 500);
  const validation = useQuery({
    queryKey: ['agents', 'validate', agent.id, debounced],
    queryFn: ({ signal }) => validateDefinition(JSON.parse(debounced!) as Definition, signal),
    enabled: debounced !== null,
    staleTime: Infinity,
    gcTime: 30_000,
  });
  const stale = (current ? JSON.stringify(current) : null) !== debounced || validation.isFetching;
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

  const goTo = (next: Tab) =>
    setParams(
      (prev) => {
        const p = new URLSearchParams(prev);
        if (next === 'resumen') p.delete('tab');
        else p.set('tab', next);
        // La vista y la corrida abierta de Pruebas son de esa pestaña.
        p.delete('vista');
        p.delete('run');
        return p;
      },
      { replace: true },
    );

  // Cambiar de pestaña conserva el borrador. Al salir de JSON, lo que esta escrito pasa al formulario:
  // si no parsea, no se sale (se perderia).
  const changeTab = (next: Tab) => {
    if (next === tab) return;
    if (tab === 'json') {
      const p = parseDefinition(jsonText);
      if (!p.ok) return notifyError(new Error(p.error), 'Corregí el JSON para salir de esta pestaña');
      setDraft(toDraft(p.value));
    } else if (next === 'json') setJsonText(toJsonText(fromDraft(draft)));
    goTo(next);
  };

  // Lleva al campo de un error: en JSON, al offset; en el formulario, a la pestaña y la seccion.
  const reveal = (path: string) => {
    if (mode === 'json') return focusOffset(editorRef.current, findPathOffset(jsonText, path));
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
    if (!current) return notifyError(new Error('Corregí el JSON antes de correr.'), 'No se puede correr');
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
          // Ya hay una en curso: se muestra en Pruebas. El borrador sigue en el estado (cambiar de pestaña no lo pierde).
          void qc.invalidateQueries({ queryKey: testKeys.runs(agent.id) });
          notifyInfo('Ya hay una corrida de pruebas en curso: seguí su avance en Pruebas.');
          goTo('pruebas');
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
    if (!current) return notifyError(new Error('Corregí el JSON antes de guardar.'), 'No se puede guardar');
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
        title: 'No se corrieron las pruebas de este cambio',
        message: 'Podés guardar igual o correr las pruebas antes de publicar. Nunca impide guardar.',
        confirmLabel: 'Guardar igual',
        cancelLabel: 'Correr pruebas',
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
            <Anchor href={`/agents/${agent.id}?tab=pruebas`} size="sm">
              Ver las pruebas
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
        setJsonText(toJsonText(saved.definition));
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
      setJsonText(toJsonText(agent.definition));
    }
  };

  const label = (path: string) => (mode === 'form' ? pathLabel(draft, path) : path);

  return (
    <Tabs value={tab} onChange={(v) => v && changeTab(v as Tab)} keepMounted>
      <UnsavedGuard dirty={dirty} />
      <PromptModal definition={current} opened={promptOpen} onClose={prompt.close} />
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

      {isEditing(tab) && (
        <Stack gap="md">
          <Card py="sm" className="def-toolbar">
            <Group justify="space-between" wrap="wrap" gap="sm">
              <Group gap="xs">
                <Text span c="dimmed" className="mono">
                  {`${agent.slug} · v${agent.version}`}
                </Text>
                {dirty && <Badge color="yellow">Cambios sin guardar</Badge>}
                {current === null ? (
                  <Badge color="red">JSON inválido</Badge>
                ) : stale ? (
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
                    disabled={!current}
                  >
                    Correr pruebas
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

          {parsedJson && !parsedJson.ok && (
            <Alert color="red" icon={<IconAlertCircle size={18} />}>
              {parsedJson.error}
            </Alert>
          )}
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

          {isPart(tab) ? (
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
          ) : (
            <Card>
              <Title order={4} mb={4}>
                Definición en JSON
              </Title>
              <Text size="xs" c="dimmed" mb="sm">
                La misma definición que arman las otras pestañas. <b>id</b> y <b>version</b> los fija el
                servidor (el slug del agente y la versión siguiente): si los cambiás acá, se ignoran.
              </Text>
              <JsonEditor value={jsonText} onChange={setJsonText} editorRef={editorRef} />
            </Card>
          )}
          <Text size="xs" c="dimmed">
            Guardar crea una versión nueva con lo de todas las pestañas; las llamadas en curso siguen con la
            suya.
          </Text>
        </Stack>
      )}

      <Tabs.Panel value="resumen">
        <WorkflowSummary definition={agent.definition} clientId={agent.client_id} />
      </Tabs.Panel>
      <Tabs.Panel value="versiones">
        <VersionsTab agent={agent} />
      </Tabs.Panel>
      <Tabs.Panel value="pruebas">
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
