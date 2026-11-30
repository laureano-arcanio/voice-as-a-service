import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Grid,
  Group,
  SimpleGrid,
  Stack,
  Switch,
  Table,
  Text,
  Title,
  Tooltip,
} from '@mantine/core';
import {
  IconArrowLeft,
  IconBan,
  IconDownload,
  IconLogin2,
  IconMessageOff,
  IconPhoneOff,
} from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router';
import { ApiError } from '@/api/errors';
import type { CallDetail, CallInfo } from '@/api/types';
import {
  CallStatusBadge,
  Dash,
  LiveBadge,
  OriginBadge,
  OutcomeBadge,
  WorkflowBadge,
} from '@/components/Badges';
import { confirmAction } from '@/components/confirm';
import { CollapsibleCard } from '@/components/CollapsibleCard';
import { PageHeader } from '@/components/PageHeader';
import { ErrorAlert, QueryState } from '@/components/QueryState';
import { useIsAdmin } from '@/features/auth/api';
import { useBlockNumber } from '@/features/contacts/api';
import { useSupportSwitch } from '@/features/support/api';
import { useAreaPath } from '@/features/support/paths';
import { formatDateTimeLong, formatDuration, formatValue } from '@/lib/format';
import { callPerson, endReasonLabel, isPersonCall } from '@/lib/labels';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  canReanalyze,
  fullRecordingUrl,
  isCallLive,
  useCallDetail,
  useCloseWhatsApp,
  useHangUp,
} from './api';
import { CreateCaseModal } from '@/features/agent-tests/CreateCaseModal';
import { useAgent } from '@/features/agents/api';
import { ChatView } from './ChatView';
import { LatencyCard } from './LatencyCard';
import { ReanalyzeButton } from './ReanalyzeButton';
import { useFreshFields } from './useFreshFields';
import { asLatency } from './types';
import { variableSourceLabel } from './variables';

export function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <Stack gap={2}>
      <Text size="xs" c="dimmed">
        {label}
      </Text>
      <Text component="div" size="sm" fw={600}>
        {children}
      </Text>
    </Stack>
  );
}

/** Respaldo de una entrante al equipo que nadie atendió (`call.team.fallback`). */
const TEAM_FALLBACK: Record<string, string> = {
  agent: 'Pasó al agente',
  member: 'Llamando a la persona de «Si nadie atiende»',
  voicemail: 'Tomó un mensaje',
  hangup: 'Cortó con un aviso',
};

/** Entrante al equipo que terminó sin que nadie atienda: "Nadie atendió" y el respaldo, si se sabe. */
function NobodyAnswered({ call }: { call: CallInfo }) {
  const fallback = call.team?.fallback ? TEAM_FALLBACK[call.team.fallback] : null;
  return (
    <Item label="Equipo">
      Nadie atendió
      {fallback && (
        <Text size="xs" c="dimmed" fw={400}>
          {fallback}
        </Text>
      )}
    </Item>
  );
}

function fieldValue(c: CallDetail, name: string): string {
  return formatValue(c.fields.find((f) => f.name === name)?.value);
}

/** El resumen del análisis, arriba de todo. */
function SummaryCard({ summary }: { summary: string }) {
  return (
    <Card>
      <Title order={4} mb="xs">
        Resumen
      </Title>
      <Text size="sm" style={{ whiteSpace: 'pre-line' }}>
        {summary}
      </Text>
    </Card>
  );
}

/** Las variables de la conversación con su fuente. Las ocultas llegan enmascaradas de la API. */
function VariablesCard({ variables }: { variables: NonNullable<CallDetail['variables']> }) {
  return (
    <Card>
      <Title order={4} mb="sm">
        Variables
      </Title>
      <Table.ScrollContainer minWidth={360}>
        <Table>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Variable</Table.Th>
              <Table.Th>Valor</Table.Th>
              <Table.Th>Fuente</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {variables.map((v) => (
              <Table.Tr key={v.name}>
                <Table.Td>
                  <Text size="sm" className="mono">
                    {v.name}
                  </Text>
                </Table.Td>
                <Table.Td>
                  {formatValue(v.value) ? (
                    <Text size="sm" style={{ whiteSpace: 'pre-line' }}>
                      {formatValue(v.value)}
                    </Text>
                  ) : (
                    <Dash />
                  )}
                </Table.Td>
                <Table.Td>
                  <Text size="xs" c="dimmed">
                    {variableSourceLabel(v.source)}
                  </Text>
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Card>
  );
}

/** El prompt renderizado del primer turno (con las variables sustituidas), plegado. */
function PromptCard({ prompt }: { prompt: string }) {
  const [open, setOpen] = useState(false);
  return (
    <CollapsibleCard title="Prompt del agente" opened={open} onToggle={() => setOpen((x) => !x)}>
      <pre className="code">{prompt}</pre>
    </CollapsibleCard>
  );
}

function FieldsCard({ c }: { c: CallDetail }) {
  const fresh = useFreshFields(c.fields);
  return (
    <Card>
      <Group gap="sm" mb="sm">
        <Title order={4}>Estado</Title>
        {(c.analysis_status === 'pending' || c.analysis_status === 'running') && (
          <Badge color="blue" variant="light">
            Analizando…
          </Badge>
        )}
        {c.analysis_status === 'failed' && <Badge color="red">No se pudo analizar</Badge>}
      </Group>
      <Table.ScrollContainer minWidth={360}>
        <Table>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>Dato</Table.Th>
              <Table.Th>Valor</Table.Th>
              <Table.Th w={110} />
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {c.fields.map((f) => (
              <Table.Tr key={f.name} className={fresh.has(f.name) ? 'just-set' : undefined}>
                <Table.Td>
                  <Text size="sm" fw={600}>
                    {f.label || f.name}
                  </Text>
                  <Text size="xs" c="dimmed">
                    {f.description}
                  </Text>
                </Table.Td>
                <Table.Td>
                  {f.value != null ? <Text size="sm">{formatValue(f.value)}</Text> : <Dash />}
                  {f.rejected != null && (
                    <Text size="xs" c="red">
                      rechazado: {formatValue(f.rejected)}
                    </Text>
                  )}
                </Table.Td>
                <Table.Td ta="right" style={{ whiteSpace: 'nowrap' }}>
                  {f.value != null && <Badge color="green">Obtenido</Badge>}
                </Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Card>
  );
}

/** Error de Meta de un envio fallido ({code, subcode, message}). */
export function waErrorText(err: Record<string, unknown> | null | undefined): string {
  if (!err) return '';
  const code = err.code != null ? String(err.code) : '';
  const hint = code === '131047' ? ' (pasaron más de 24 h desde el último mensaje del contacto)' : '';
  return `${code ? `${code}: ` : ''}${typeof err.message === 'string' ? err.message : ''}${hint}`;
}

function CallHeader({ c }: { c: CallDetail }) {
  const isAdmin = useIsAdmin();
  const { enter } = useSupportSwitch();
  const call = c.call;
  const wa = c.whatsapp;
  const total = c.fields.length;
  const captured = c.fields.filter((f) => f.value != null).length;
  // Directa o entrante del equipo: no hay agente, ni datos que obtener, ni resultado.
  const person = call ? callPerson(call) : null;
  const agentless = isPersonOnly(c);
  // Entrante al equipo sin atender: team.answered falso (o terminó en team_no_answer, llamadas sin equipo anotado).
  const nobodyAnswered = call?.team?.answered === false || call?.ended_reason === 'team_no_answer';
  return (
    <Card>
      <SimpleGrid cols={{ base: 2, sm: 3, lg: 6 }} spacing="md" verticalSpacing="md">
        <Item label="Contacto">
          {fieldValue(c, 'contact_name') || wa?.contact_name || call?.contact_name || '–'}
        </Item>
        <Item label="Empresa">
          {fieldValue(c, 'company_name') || fieldValue(c, 'company_context') || '–'}
        </Item>
        <Item label="Origen">
          {wa ? (
            <OriginBadge mode="whatsapp" phone={wa.wa_id} wrap />
          ) : (
            <OriginBadge
              mode={call ? call.mode : 'api'}
              phone={call?.phone}
              answeredBy={call?.answered_by}
              wrap
            />
          )}
        </Item>
        <Item label="Número del cliente">
          {(wa ? wa.business_number : call?.client_number) ? (
            <span className="mono">{wa ? wa.business_number : call?.client_number}</span>
          ) : (
            '–'
          )}
        </Item>
        <Item label="Fecha">{formatDateTimeLong(c.created_at)}</Item>
        {wa ? (
          <>
            <Item label="Último mensaje">{formatDateTimeLong(wa.last_user_at)}</Item>
            <Item label="Envíos fallidos">
              {wa.failed_messages ? (
                <Text span inherit c="red">
                  {wa.failed_messages}
                </Text>
              ) : (
                0
              )}
            </Item>
          </>
        ) : (
          <>
            <Item label="Estado">
              <CallStatusBadge status={call?.status} endedReason={call?.ended_reason} />
            </Item>
            <Item label="Duración">
              <span className="mono">{formatDuration(call?.duration_seconds)}</span>
            </Item>
            <Item label="Fin de llamada">{endReasonLabel(call?.ended_reason)}</Item>
          </>
        )}
        {!agentless && (
          <>
            <Item label="Datos obtenidos">
              {captured} de {total}
            </Item>
            <Item label="Resultado">
              {c.outcome ? <OutcomeBadge label={c.outcome} /> : '–'}
            </Item>
          </>
        )}
        {call && nobodyAnswered && <NobodyAnswered call={call} />}
        {agentless ? (
          !nobodyAnswered && (
            <Item label={person?.verb ?? 'Atendió'}>{call?.team?.person ?? person?.name ?? '–'}</Item>
          )
        ) : (
          <Item label="Agente">
            {c.agent_id && isAdmin && c.client_id ? (
              // El editor del agente es del panel del cliente: el admin entra como el cliente.
              <Anchor
                component="button"
                type="button"
                onClick={() => void enter(c.client_id!, `/agents/${c.agent_id}`)}
                size="sm"
                fw={600}
              >
                {c.agent_name ?? 'Agente'}
              </Anchor>
            ) : c.agent_id && !isAdmin ? (
              <Anchor component={Link} to={`/agents/${c.agent_id}`} size="sm" fw={600}>
                {c.agent_name ?? 'Agente'}
              </Anchor>
            ) : (
              (c.agent_name ?? '–')
            )}
            {c.agent_version != null && (
              <Text span c="dimmed" className="mono">
                {' '}
                v{c.agent_version}
              </Text>
            )}
          </Item>
        )}
        {isAdmin && c.client_name && <Item label="Cliente">{c.client_name}</Item>}
      </SimpleGrid>
      {call?.opted_out_confirmed && (
        <Alert color="yellow" mt="md" title="Contacto que pidió no recibir llamadas">
          Se lo llamó igual{call.user_name ? `: lo confirmó ${call.user_name}` : ' con confirmación'}.
        </Alert>
      )}
      {call?.error && (
        <Alert color="red" mt="md" title="Error">
          {call.error}
        </Alert>
      )}
      {wa?.last_error && (
        <Alert color="red" mt="md" title="Último envío fallido">
          {waErrorText(wa.last_error)}
        </Alert>
      )}
    </Card>
  );
}

/** Llamada de una persona del equipo sin agente (directa o entrante del equipo): no hay datos ni resultado. */
function isPersonOnly(c: CallDetail): boolean {
  return !c.agent_id && !!c.call && isPersonCall(c.call);
}

/** Directa o entrante del equipo: no hay agente ni interesado; el otro lado es el contacto o quien llamó. */
function personLabels(c: CallDetail): { agentLabel?: string; userLabel?: string } {
  if (c.agent_id || !c.call) return {};
  if (c.call.mode === 'directa') return { agentLabel: 'Mensaje automático', userLabel: 'Contacto' };
  if (isPersonCall(c.call)) return { agentLabel: 'Mensaje automático', userLabel: 'Quien llamó' };
  return {};
}

function ChatCard({ c, live }: { c: CallDetail; live: boolean }) {
  const [showLlm, setShowLlm] = useState(false);
  const [caseTurn, setCaseTurn] = useState<number | null>(null);
  const agent = useAgent(c.agent_id ?? undefined);
  const ownAgent = !!(agent.data?.definition as { external?: unknown } | undefined)?.external;
  // "Salida del LLM" es vocabulario interno: el cliente lo ve como detalle tecnico.
  const llmTitle = useIsAdmin() ? 'Salida del LLM' : 'Detalle técnico';
  return (
    <Card>
      <Group justify="space-between" mb="sm">
        <Group gap="xs">
          <Title order={4}>Conversación</Title>
          {live && <LiveBadge>{c.whatsapp ? 'Activa' : 'En vivo'}</LiveBadge>}
        </Group>
        <Switch
          size="sm"
          label={llmTitle}
          checked={showLlm}
          onChange={(e) => setShowLlm(e.currentTarget.checked)}
        />
      </Group>
      {c.full_recording && <FullRecording id={c.id} />}
      <ChatView
        messages={c.messages}
        showLlm={showLlm}
        llmTitle={llmTitle}
        conversationId={c.id}
        {...personLabels(c)}
        onCreateCase={c.agent_id && !ownAgent ? (userIndex) => setCaseTurn(userIndex) : undefined}
      />
      {c.agent_id && caseTurn != null && (
        <CreateCaseModal
          agentId={c.agent_id}
          clientId={c.client_id}
          conversationId={c.id}
          messageIndex={caseTurn}
          opened
          onClose={() => setCaseTurn(null)}
        />
      )}
    </Card>
  );
}

/** Grabacion completa (opcion "Grabar la llamada completa" del numero), arriba de la transcripcion. */
function FullRecording({ id }: { id: string }) {
  const url = fullRecordingUrl(id);
  return (
    <Stack gap={4} mb="md" className="full-recording">
      <Group justify="space-between" gap="sm">
        <Text size="sm" fw={600}>
          Llamada completa
        </Text>
        <Button
          component="a"
          href={url}
          download
          size="compact-sm"
          variant="subtle"
          leftSection={<IconDownload size={14} />}
        >
          Descargar
        </Button>
      </Group>
      <audio controls preload="metadata" src={url} aria-label="Llamada completa" />
      <Text size="xs" c="dimmed">
        Estéreo: a la izquierda quien está en el teléfono, a la derecha lo que escuchó.
      </Text>
    </Stack>
  );
}

/** Cierra el chat: el proximo mensaje del contacto empieza otra conversacion, con la version
 * vigente del agente (esta corre siempre con la version con que empezo). */
function CloseWhatsAppButton({ c }: { c: CallDetail }) {
  const close = useCloseWhatsApp(c.id);
  const who = c.whatsapp?.contact_name || c.whatsapp?.wa_id;
  const run = async () => {
    const ok = await confirmAction({
      title: 'Cerrar conversación',
      message: `¿Cerrar la conversación con ${who}? El próximo mensaje de este contacto empieza una conversación nueva, con la versión vigente del agente. Esta queda en el historial.`,
      confirmLabel: 'Cerrar',
    });
    if (!ok) return;
    close.mutate(undefined, {
      onSuccess: () => notifySuccess('Conversación cerrada.'),
      onError: (e) => notifyError(e, 'No se pudo cerrar. Probá de nuevo.'),
    });
  };
  return (
    <Button
      variant="default"
      leftSection={<IconMessageOff size={18} />}
      onClick={() => void run()}
      loading={close.isPending}
    >
      Cerrar conversación
    </Button>
  );
}

/** Corta la llamada en curso: la otra punta queda colgada y la llamada termina como "hangup_by_user". */
function HangUpButton({ c }: { c: CallDetail }) {
  const hangUp = useHangUp(c.id);
  const run = async () => {
    const ok = await confirmAction({
      title: 'Cortar llamada',
      message: `¿Cortar la llamada${c.call?.phone ? ` con ${c.call.phone}` : ''}? Se cuelga en el momento.`,
      confirmLabel: 'Cortar',
      danger: true,
    });
    if (!ok) return;
    hangUp.mutate(undefined, {
      onSuccess: () => notifySuccess('Llamada cortada.'),
      onError: (e) => notifyError(e, 'No se pudo cortar la llamada'),
    });
  };
  return (
    <Button
      color="red"
      leftSection={<IconPhoneOff size={18} />}
      onClick={() => void run()}
      loading={hangUp.isPending}
    >
      Cortar llamada
    </Button>
  );
}

/** Bloquea el numero que llamo: sus proximas llamadas entrantes se cortan sin atender. */
function BlockCallerButton({ c }: { c: CallDetail }) {
  const block = useBlockNumber();
  const phone = c.call?.phone ?? '';
  const run = async () => {
    const ok = await confirmAction({
      title: `Bloquear ${phone}`,
      message:
        'Sus próximas llamadas a los números de este cliente se cortan sin atender. Se desbloquea en Tus clientes, Números bloqueados.',
      confirmLabel: 'Bloquear',
      danger: true,
    });
    if (!ok) return;
    block.mutate(
      { phone, note: `Desde la conversación ${c.id.slice(0, 8)}`, clientId: c.client_id ?? undefined },
      {
        onSuccess: (b) => notifySuccess(`${b.phone} bloqueado.`),
        onError: (e) => notifyError(e, 'No se pudo bloquear'),
      },
    );
  };
  return (
    <Button
      variant="default"
      leftSection={<IconBan size={18} />}
      onClick={() => void run()}
      loading={block.isPending}
    >
      Bloquear número
    </Button>
  );
}

function DetailActions({ c, live }: { c: CallDetail; live: boolean }) {
  const isAdmin = useIsAdmin();
  const { enter, pending } = useSupportSwitch();
  const canView = isAdmin && !!c.client_id;
  const canHangUp = !!c.call && live;
  const canBlock = c.call?.mode === 'entrante' && !!c.call.phone;
  const canClose = !!c.whatsapp && !c.whatsapp.closed_at;
  // Re-analizar: con la llamada terminada; el propio botón se oculta si el usuario no es Admin del cliente.
  const canRerun = canReanalyze({
    has_analysis: c.has_analysis,
    status: c.call?.status,
    analysis_status: c.analysis_status,
  });
  if (!canView && !canHangUp && !canBlock && !canClose && !canRerun) return null;
  return (
    <Group gap="sm">
      {canView && (
        <Tooltip label="Abrir esta conversación en el panel del cliente" withArrow>
          <Button
            variant="default"
            leftSection={<IconLogin2 size={18} />}
            loading={pending}
            onClick={() => void enter(c.client_id!, `/calls/${c.id}`)}
          >
            Ver como el cliente
          </Button>
        </Tooltip>
      )}
      {canRerun && (
        <ReanalyzeButton
          conversationId={c.id}
          agentVersion={c.agent_version}
          hasAnalysis={c.has_analysis}
          callStatus={c.call?.status}
          analysisStatus={c.analysis_status}
        />
      )}
      {canBlock && <BlockCallerButton c={c} />}
      {canHangUp && <HangUpButton c={c} />}
      {canClose && <CloseWhatsAppButton c={c} />}
    </Group>
  );
}

export function CallDetailPage() {
  const { id } = useParams();
  const query = useCallDetail(id);
  const live = isCallLive(query.data);
  const isAdmin = useIsAdmin();
  const areaPath = useAreaPath();
  // Desde Mensajes (chats de WhatsApp) el botón vuelve a Mensajes.
  const fromMessages = useSearchParams()[0].get('from') === 'mensajes';

  const back = (
    <Button
      component={Link}
      to={areaPath(fromMessages ? '/mensajes' : '/calls')}
      variant="subtle"
      size="compact-sm"
      leftSection={<IconArrowLeft size={16} />}
      w="fit-content"
    >
      {fromMessages ? 'Mensajes' : 'Conversaciones'}
    </Button>
  );

  if (query.isError && query.error instanceof ApiError && query.error.status === 404) {
    return (
      <>
        <PageHeader title="Conversación" above={back} />
        <ErrorAlert error={query.error} />
      </>
    );
  }

  return (
    <>
      <PageHeader
        above={back}
        docTitle="Conversación"
        title={
          <Group gap="sm" component="span">
            Conversación
            {query.data && !isPersonOnly(query.data) && <WorkflowBadge status={query.data.workflow_status} />}
            {query.data?.whatsapp?.closed_at && <Badge color="gray">Cerrada</Badge>}
          </Group>
        }
        actions={query.data ? <DetailActions c={query.data} live={live} /> : undefined}
      />
      <QueryState query={query}>
        {(c) => {
          // Las del sistema siempre están: sin ninguna de usuario, la tabla no se muestra (conversación vieja).
          const variables = c.variables ?? [];
          const hasUserVariables = variables.some((v) => v.source !== 'system');
          return (
            <Stack gap="md">
              {c.summary && <SummaryCard summary={c.summary} />}
              <CallHeader c={c} />
              {isPersonOnly(c) ? (
                // Sin agente no hay datos que obtener: la conversación ocupa todo el ancho.
                <ChatCard c={c} live={live} />
              ) : (
                <Grid gutter="md">
                  <Grid.Col span={{ base: 12, lg: 5 }}>
                    <Stack gap="md">
                      {hasUserVariables && <VariablesCard variables={variables} />}
                      {!isPersonOnly(c) && <FieldsCard c={c} />}
                    </Stack>
                  </Grid.Col>
                  <Grid.Col span={{ base: 12, lg: 7 }}>
                    <ChatCard c={c} live={live} />
                  </Grid.Col>
                </Grid>
              )}
              {c.system_prompt && <PromptCard prompt={c.system_prompt} />}
              <LatencyCard latency={asLatency(c.call?.latency)} folded={!isAdmin} />
            </Stack>
          );
        }}
      </QueryState>
    </>
  );
}
