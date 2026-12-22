import { Anchor, Badge, Button, Card, Grid, Group, SimpleGrid, Stack, Switch, Table, Text, Title } from '@mantine/core';
import { IconArrowLeft } from '@tabler/icons-react';
import { useState } from 'react';
import { Link, useParams } from 'react-router';
import { ApiError } from '@/api/errors';
import { Dash } from '@/components/Badges';
import { PageHeader } from '@/components/PageHeader';
import { ErrorAlert, QueryState } from '@/components/QueryState';
import { useIsAdmin } from '@/features/auth/api';
import { canReanalyze } from '@/features/calls/api';
import { ChatView } from '@/features/calls/ChatView';
import { Item } from '@/features/calls/CallDetailPage';
import { ReanalyzeButton } from '@/features/calls/ReanalyzeButton';
import { useAreaPath } from '@/features/support/paths';
import { formatDateTimeLong, formatDuration, formatValue } from '@/lib/format';
import { useWebChat, webChatKeys } from './api';
import { CLOSE_REASON } from './labels';
import { ConversionBadge, WebChatStatusBadge } from './WebChatsTable';

/** Los datos que tomó el agente: valor y si el motor lo rechazó. */
function FieldsCard({ fields }: { fields: { name: string; label: string; description: string; value: unknown; rejected?: unknown }[] }) {
  if (!fields.length) {
    return (
      <Card>
        <Title order={4} mb="sm">Datos</Title>
        <Text c="dimmed" size="sm">El agente no tiene datos configurados.</Text>
      </Card>
    );
  }
  const captured = fields.filter((f) => f.value != null && f.value !== '').length;
  return (
    <Card>
      <Group gap="sm" mb="sm">
        <Title order={4}>Datos</Title>
        <Badge color="gray">{captured} de {fields.length}</Badge>
      </Group>
      <Table.ScrollContainer minWidth={280}>
        <Table>
          <Table.Tbody>
            {fields.map((f) => (
              <Table.Tr key={f.name}>
                <Table.Td>
                  <Text size="sm" fw={600}>{f.label || f.name}</Text>
                  <Text size="xs" c="dimmed">{f.description}</Text>
                  {f.rejected != null && (
                    <Text size="xs" c="red">rechazado: {formatValue(f.rejected)}</Text>
                  )}
                </Table.Td>
                <Table.Td ta="right">{f.value != null && f.value !== '' ? formatValue(f.value) : <Dash />}</Table.Td>
              </Table.Tr>
            ))}
          </Table.Tbody>
        </Table>
      </Table.ScrollContainer>
    </Card>
  );
}

/** Detalle de una conversación del chat web (docs/features/CHAT_WEB.md, "Panel: Chat web"). */
export function WebChatDetailPage() {
  const { id } = useParams();
  const query = useWebChat(id);
  const areaPath = useAreaPath();
  const isAdmin = useIsAdmin();
  const [showLlm, setShowLlm] = useState(false);
  // "Salida del LLM" es vocabulario interno: el cliente lo ve como detalle técnico.
  const llmTitle = isAdmin ? 'Salida del LLM' : 'Detalle técnico';
  const c = query.data;
  const canRerun =
    !!c &&
    c.status !== 'active' &&
    canReanalyze({ has_analysis: c.has_analysis, status: c.status, analysis_status: c.analysis_status });

  const back = (
    <Button
      component={Link}
      to={areaPath('/chat-web')}
      variant="subtle"
      size="compact-sm"
      leftSection={<IconArrowLeft size={16} />}
      w="fit-content"
    >
      Chat web
    </Button>
  );

  if (query.isError && query.error instanceof ApiError && query.error.status === 404) {
    return (
      <>
        <PageHeader title="Chat web" above={back} />
        <ErrorAlert error={query.error} />
      </>
    );
  }

  return (
    <>
      <PageHeader
        above={back}
        docTitle="Chat web"
        title={
          <Group gap="sm" component="span">
            Chat web
            {query.data && <WebChatStatusBadge status={query.data.status} />}
          </Group>
        }
        actions={
          canRerun && c ? (
            <ReanalyzeButton
              conversationId={c.id}
              agentVersion={c.agent_version}
              hasAnalysis={c.has_analysis}
              callStatus={c.status}
              analysisStatus={c.analysis_status}
              extraKeys={[webChatKeys.all]}
            />
          ) : undefined
        }
      />
      <QueryState query={query}>
        {(c) => (
          <Stack gap="md">
            <Card>
              <SimpleGrid cols={{ base: 2, sm: 3, lg: 4 }}>
                <Item label="Agente">
                  {c.agent_name ?? '–'}
                  {c.agent_version != null && (
                    <Text span c="dimmed" className="mono"> v{c.agent_version}</Text>
                  )}
                </Item>
                {isAdmin && c.client_name && <Item label="Cliente">{c.client_name}</Item>}
                <Item label="Sitio">{formatValue(c.site_host) || <Dash />}</Item>
                <Item label="Página">
                  {c.page_url ? (
                    <Anchor href={c.page_url} target="_blank" rel="noopener noreferrer" size="sm">
                      {c.page_url.replace(/^https?:\/\//, '')}
                    </Anchor>
                  ) : (
                    <Dash />
                  )}
                </Item>
                <Item label="Inicio">{formatDateTimeLong(c.started_at)}</Item>
                <Item label="Último mensaje">{formatDateTimeLong(c.last_message_at)}</Item>
                <Item label="Turnos">{c.turns}</Item>
                <Item label="Duración">
                  <span className="mono">{formatDuration(c.duration_seconds)}</span>
                </Item>
                <Item label="Datos">
                  <ConversionBadge conversion={c.conversion} />
                </Item>
                <Item label="Cierre">
                  {c.close_reason ? CLOSE_REASON[c.close_reason] ?? c.close_reason : 'Abierta'}
                </Item>
                {c.outcome && <Item label="Resultado">{c.outcome}</Item>}
                {c.post_call_status && <Item label="Post-call">{c.post_call_status}</Item>}
              </SimpleGrid>
              {c.post_call_note && (
                <Text size="sm" mt="sm" c="dimmed">Post-call: {c.post_call_note}</Text>
              )}
            </Card>
            <Grid gutter="md">
              <Grid.Col span={{ base: 12, lg: 5 }}>
                <Stack gap="md">
                  <FieldsCard fields={c.fields} />
                  {c.summary && (
                    <Card>
                      <Title order={4} mb="sm">Resumen</Title>
                      <Text size="sm">{c.summary}</Text>
                    </Card>
                  )}
                </Stack>
              </Grid.Col>
              <Grid.Col span={{ base: 12, lg: 7 }}>
                <Card>
                  <Group justify="space-between" mb="sm">
                    <Title order={4}>Conversación</Title>
                    <Switch
                      size="sm"
                      label={llmTitle}
                      checked={showLlm}
                      onChange={(e) => setShowLlm(e.currentTarget.checked)}
                    />
                  </Group>
                  <ChatView
                    messages={c.messages}
                    showLlm={showLlm}
                    llmTitle={llmTitle}
                    conversationId={c.id}
                    media={c.media}
                    markdown
                  />
                </Card>
              </Grid.Col>
            </Grid>
          </Stack>
        )}
      </QueryState>
    </>
  );
}
