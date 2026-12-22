import { Anchor, Button, Card, Group, SimpleGrid, Stack, Text } from '@mantine/core';
import { IconArrowLeft } from '@tabler/icons-react';
import { Link, useParams } from 'react-router';
import { ApiError } from '@/api/errors';
import type { ChatMessage } from '@/api/types';
import { PageHeader } from '@/components/PageHeader';
import { ErrorAlert, QueryState } from '@/components/QueryState';
import { useIsAdmin } from '@/features/auth/api';
import { ChatView } from '@/features/calls/ChatView';
import { Item, waErrorText } from '@/features/calls/CallDetailPage';
import { useSupportSwitch } from '@/features/support/api';
import { useAreaPath } from '@/features/support/paths';
import { formatDateTimeLong, formatValue } from '@/lib/format';
import type { MessageDetail } from './api';
import { useMessage } from './api';
import { useWaAccounts, useWaTemplates } from '@/features/whatsapp/api';
import { errorText, kindLabel, phoneText } from './labels';
import { findTemplate, renderTemplate, type TemplateParam } from './templateText';
import { StatusBadge } from './MessagesTable';

type Detail = {
  body?: string;
  template?: { name?: string; language?: string | null; params?: TemplateParam[] };
};

/** Plantilla enviada: "Plantilla nombre (idioma)" y un renglón `nombre: valor` por parámetro. */
function templateSummary(m: MessageDetail): string {
  const t = (m.detail as Detail).template;
  if (!t?.name) return '';
  const head = `Plantilla ${t.name}${t.language ? ` (${t.language})` : ''}`;
  const lines = (t.params ?? []).map((p, i) => `${p.name || i + 1}: ${p.value ?? ''}`);
  return [head, ...lines].join('\n');
}

const digits = (s: string | null | undefined) => (s ?? '').replace(/\D/g, '');

/** Un mensaje saliente de la plataforma (aviso al equipo, campaña, eco de la app): una sola burbuja. */
export function MessageDetailPage() {
  const { id } = useParams();
  const query = useMessage(id);
  const areaPath = useAreaPath();
  const isAdmin = useIsAdmin();
  const { enter } = useSupportSwitch();
  const m0 = query.data;
  // El cuerpo de una plantilla vive en Meta: se busca en la cuenta de la línea (cache largo, no se le pega a Meta en cada detalle).
  const tpl = (m0?.detail as Detail | undefined)?.template;
  const accounts = useWaAccounts(isAdmin ? (m0?.client_id ?? undefined) : undefined);
  const account = tpl?.name
    ? (accounts.data ?? []).find((a) => digits(a.display_phone_number) === digits(m0?.business_number))
    : undefined;
  const templates = useWaTemplates(account?.id, 10 * 60_000);
  const found = tpl?.name ? findTemplate(templates.data, tpl.name, tpl.language) : undefined;

  const back = (
    <Button
      component={Link}
      to={areaPath('/mensajes')}
      variant="subtle"
      size="compact-sm"
      leftSection={<IconArrowLeft size={16} />}
      w="fit-content"
    >
      Mensajes
    </Button>
  );

  if (query.isError && query.error instanceof ApiError && query.error.status === 404) {
    return (
      <>
        <PageHeader title="Mensaje" above={back} />
        <ErrorAlert error={query.error} />
      </>
    );
  }

  return (
    <>
      <PageHeader
        above={back}
        docTitle="Mensaje"
        title={
          <Group gap="sm" component="span">
            Mensaje
            {query.data && <StatusBadge status={query.data.status} error={query.data.error} />}
          </Group>
        }
      />
      <QueryState query={query}>
        {(m) => {
          const err = errorText(m.error, waErrorText);
          const body = (m.detail as Detail).body;
          const rendered = found ? renderTemplate(found.components ?? [], tpl?.params ?? []) : '';
          const summary = body ? '' : templateSummary(m);
          // Con la plantilla de Meta la burbuja lleva el texto que llegó; si no, lo que se guardó al enviar.
          const text = body || rendered || summary;
          const messages: ChatMessage[] = text
            ? [{ role: 'assistant', text, at: m.created_at ?? undefined } as ChatMessage]
            : [];
          return (
            <Stack gap="md">
              <Card>
                <SimpleGrid cols={{ base: 2, sm: 3, lg: 4 }}>
                  <Item label="Destinatario">{formatValue(m.name) || '–'}</Item>
                  <Item label="Número">
                    {m.wa_id ? <span className="mono">{phoneText(m.wa_id)}</span> : '–'}
                  </Item>
                  <Item label="Línea">
                    {m.business_number ? <span className="mono">{m.business_number}</span> : '–'}
                  </Item>
                  <Item label="Tipo">{kindLabel(m)}</Item>
                  {m.area_name && <Item label="Área">{m.area_name}</Item>}
                  {isAdmin && m.client_name && <Item label="Cliente">{m.client_name}</Item>}
                  <Item label="Fecha">{formatDateTimeLong(m.created_at)}</Item>
                  <Item label="Estado">
                    <StatusBadge status={m.status} />
                  </Item>
                  {err && (
                    <Item label="Error">
                      <Text span inherit c="red">
                        {err}
                      </Text>
                    </Item>
                  )}
                </SimpleGrid>
                <Group gap="md" mt="sm">
                  {m.conversation_id && (
                    <Anchor
                      component={Link}
                      to={areaPath(
                        `/calls/${m.conversation_id}${m.origin_kind === 'chat' ? '?from=mensajes' : ''}`,
                      )}
                      size="sm"
                    >
                      Ver conversación de origen
                    </Anchor>
                  )}
                  {m.reply_conversation_id && (
                    <Anchor
                      component={Link}
                      to={areaPath(`/calls/${m.reply_conversation_id}?from=mensajes`)}
                      size="sm"
                    >
                      Ver la respuesta
                    </Anchor>
                  )}
                  {m.campaign &&
                    (isAdmin && m.client_id ? (
                      <Anchor
                        component="button"
                        type="button"
                        size="sm"
                        onClick={() => void enter(m.client_id!, `/campaigns/${m.campaign!.id}`)}
                      >
                        Campaña: {m.campaign.name}
                      </Anchor>
                    ) : (
                      <Anchor component={Link} to={`/campaigns/${m.campaign.id}`} size="sm">
                        Campaña: {m.campaign.name}
                      </Anchor>
                    ))}
                </Group>
              </Card>
              {/* Sin texto (un envío que no salió) no hay burbuja: el estado y el motivo están arriba. */}
              {messages.length > 0 && (
                <Card>
                  <ChatView messages={messages} agentLabel={m.direction === 'out' ? 'Enviado' : 'Recibido'} />
                  {rendered && (
                    <Text size="xs" c="dimmed" mt="sm" style={{ whiteSpace: 'pre-line' }}>
                      {summary}
                      {'\n'}Texto actual de la plantilla en Meta: si la editaron después, puede no ser el que
                      se envió.
                    </Text>
                  )}
                </Card>
              )}
            </Stack>
          );
        }}
      </QueryState>
    </>
  );
}
