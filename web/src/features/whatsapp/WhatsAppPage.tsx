import {
  ActionIcon,
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Menu,
  Select,
  Stack,
  Table,
  Text,
  Tooltip,
} from '@mantine/core';
import {
  IconArchive,
  IconBrandWhatsapp,
  IconDots,
  IconKey,
  IconLink,
  IconPencil,
  IconPhone,
  IconPlayerPause,
  IconPlayerPlay,
  IconPlus,
  IconQrcode,
  IconRefresh,
  IconRepeat,
  IconRoute,
  IconTemplate,
} from '@tabler/icons-react';
import { useState } from 'react';
import type { WaAccount } from '@/api/types';
import { confirmAction } from '@/components/confirm';
import { PageHeader } from '@/components/PageHeader';
import { PlanAlert } from '@/components/PlanGate';
import { useFeatureLock } from '@/features/billing/features';
import { EmptyState, QueryState } from '@/components/QueryState';
import { useAgents } from '@/features/agents/api';
import { useCurrentUser } from '@/features/auth/api';
import { formatDate } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import { EditWaAccountModal, NewWaAccountModal, QrCallsModal } from './AccountModal';
import {
  useArchiveWaAccount,
  useDeactivateWaAccount,
  useRefreshWaAccount,
  useUpdateWaAccount,
  useWaAccounts,
  useWaConfig,
} from './api';
import {
  WA_ATTENDANCE,
  WA_MANAGER_URL,
  WA_QR_STATUS_HELP,
  WA_QUALITY,
  WA_SOURCE,
  WA_STATUS,
  WA_STATUS_HELP,
  waStatusReason,
} from './labels';
import { OwnAppModal, WebhookDataModal } from './OwnAppModal';
import { QrModal } from './QrModal';
import { RegisterModal } from './RegisterModal';
import { WaRoutesModal } from './RoutesModal';
import { SignupModal } from './SignupModal';
import { TemplatesCard } from './Templates';

type Dialog =
  | { kind: 'signup' }
  | { kind: 'qr'; account?: WaAccount }
  | { kind: 'manual' }
  | { kind: 'own-app' }
  | { kind: 'own-app-update'; account: WaAccount }
  | { kind: 'webhook'; account: WaAccount }
  | { kind: 'edit'; account: WaAccount }
  | { kind: 'qr-calls'; account: WaAccount }
  | { kind: 'routes'; account: WaAccount }
  | { kind: 'register'; account: WaAccount }
  | null;

function dash() {
  return (
    <Text span inherit c="dimmed">
      –
    </Text>
  );
}

function StatusCell({ account }: { account: WaAccount }) {
  const st = WA_STATUS[account.status] ?? { label: account.status, color: 'gray' };
  const statusHelp = account.source === 'qr' ? WA_QR_STATUS_HELP : WA_STATUS_HELP;
  const help = [waStatusReason(account.status_reason, account.source), statusHelp[account.status]]
    .filter(Boolean)
    .join(' · ');
  return (
    <Group gap={4} wrap="nowrap">
      <Tooltip label={help} multiline w={280} withArrow disabled={!help}>
        <Badge color={st.color}>{st.label}</Badge>
      </Tooltip>
      {!account.active && <Badge color="gray">Inactivo</Badge>}
    </Group>
  );
}

function QualityCell({ account }: { account: WaAccount }) {
  const q = account.quality_rating ? WA_QUALITY[account.quality_rating] : undefined;
  if (!q && !account.messaging_limit) return dash();
  return (
    <Stack gap={2}>
      {q && <Badge color={q.color}>{q.label}</Badge>}
      {account.messaging_limit && (
        <Text size="xs" c="dimmed" className="mono">
          {account.messaging_limit}
        </Text>
      )}
    </Stack>
  );
}

/** Agente que atiende el numero, editable en la fila. */
function WaAgentSelect({ account }: { account: WaAccount }) {
  const agents = useAgents(account.client_id, false);
  const update = useUpdateWaAccount();
  const data = (agents.data ?? []).map((a) => ({ value: a.id, label: a.name }));
  // El agente actual puede estar archivado: se sigue mostrando.
  if (!data.some((o) => o.value === account.agent_id)) {
    data.push({ value: account.agent_id, label: `${account.agent_name ?? 'Agente'} (archivado)` });
  }
  return (
    <Stack gap={2}>
      <Select
        size="xs"
        w={200}
        data={data}
        value={account.agent_id}
        searchable
        allowDeselect={false}
        disabled={update.isPending}
        aria-label={`Agente de ${account.display_phone_number}`}
        onChange={(agentId) =>
          agentId &&
          agentId !== account.agent_id &&
          update.mutate(
            { id: account.id, body: { agent_id: agentId } },
            {
              onSuccess: (a) =>
                notifySuccess(`${a.display_phone_number} lo atiende ${a.agent_name ?? 'el agente'}.`),
              onError: (e) => notifyError(e),
            },
          )
        }
      />
      <Group gap={4}>
        <Badge
          size="xs"
          variant="light"
          color={WA_ATTENDANCE[account.attendance ?? 'agent']?.color ?? 'gray'}
        >
          {WA_ATTENDANCE[account.attendance ?? 'agent']?.label ?? account.attendance}
        </Badge>
        {account.routes.length > 0 && (
          <Text size="xs" c="dimmed">
            {account.routes.length === 1
              ? '1 regla por contacto'
              : `${account.routes.length} reglas por contacto`}
          </Text>
        )}
      </Group>
    </Stack>
  );
}

// Qué falta hacer del lado de Meta o del dispositivo, según cómo se conectó el número.
const ARCHIVE_NOTE: Record<string, string> = {
  qr: 'Se cierra la sesión y el dispositivo desaparece de "Dispositivos vinculados".',
  coexistence:
    'El WhatsApp Business del celular sigue andando. Para desconectar la plataforma del todo, hacelo desde la configuración de la cuenta en la app.',
  embedded_signup:
    'El número sigue en la cuenta de WhatsApp Business de Meta. Para usarlo en otro lado, gestionalo en WhatsApp Manager.',
  own_app: 'Quitá la URL de webhook de tu app de Meta.',
};

export function WhatsAppPage() {
  const me = useCurrentUser();
  // Un admin en soporte opera nuestra WABA compartida (alta manual, edicion, registro).
  const support = !!me.support;
  const accounts = useWaAccounts();
  const config = useWaConfig();
  const deactivate = useDeactivateWaAccount();
  const archive = useArchiveWaAccount();
  // Archivar es de quien administra el cliente (el Usuario recibe 403).
  const canArchive = me.role === 'admin' || support || me.client_role === 'admin';
  const update = useUpdateWaAccount();
  const refresh = useRefreshWaAccount();
  const [dialog, setDialog] = useState<Dialog>(null);
  const [templatesFor, setTemplatesFor] = useState<string | null>(null);

  const list = accounts.data ?? [];
  // Registro, datos de Meta y plantillas: el cliente solo en numeros con su propio token. Los de
  // alta manual usan el token de nuestro portafolio (la API da 403, salvo en soporte). Las cuentas
  // por QR no usan la API de Meta: no tienen plantillas ni registro.
  const canManage = (a: WaAccount) => a.source !== 'qr' && (support || a.has_token);
  const manageable = list.filter(canManage);
  // Sin elegir, las plantillas son las del primer numero.
  const templatesAccount =
    templatesFor && manageable.some((a) => a.id === templatesFor)
      ? templatesFor
      : (manageable[0]?.id ?? null);
  const waLock = useFeatureLock('whatsapp');
  const planReason = waLock.locked ? `Tu plan ${waLock.tierName} no incluye WhatsApp.` : '';
  const qrLock = useFeatureLock('whatsapp_qr');

  const doDeactivate = async (a: WaAccount) => {
    const ok = await confirmAction({
      title: `Desactivar ${a.display_phone_number}`,
      message:
        'Los mensajes que lleguen a este número dejan de responderse (quedan registrados como ignorados). Las conversaciones anteriores se conservan.',
      confirmLabel: 'Desactivar',
      danger: true,
    });
    if (ok) {
      deactivate.mutate(a.id, {
        onSuccess: () => notifySuccess(`${a.display_phone_number} desactivado.`),
        onError: (e) => notifyError(e),
      });
    }
  };

  const doArchive = async (a: WaAccount) => {
    const ok = await confirmAction({
      title: `¿Archivar ${a.display_phone_number || a.name}?`,
      message: (
        <Stack gap="xs">
          <Text size="sm">
            Deja de atender y no se puede volver a activar. Se cierran las conversaciones abiertas y las
            derivaciones en curso. El historial queda en Mensajes y Reportes, y el número se puede volver a
            conectar. El agente que lo atiende ya no se va a poder borrar, solo archivar.
          </Text>
          {ARCHIVE_NOTE[a.source ?? 'manual'] && <Text size="sm">{ARCHIVE_NOTE[a.source ?? 'manual']}</Text>}
        </Stack>
      ),
      confirmLabel: 'Archivar',
      danger: true,
    });
    if (ok) {
      archive.mutate(a.id, {
        onSuccess: () => notifySuccess(`${a.display_phone_number || a.name} archivado.`),
        onError: (e) => notifyError(e),
      });
    }
  };

  const doActivate = (a: WaAccount) =>
    update.mutate(
      { id: a.id, body: { active: true } },
      {
        onSuccess: () => notifySuccess(`${a.display_phone_number} vuelve a responder.`),
        onError: (e) => notifyError(e),
      },
    );

  const doRefresh = (a: WaAccount) =>
    refresh.mutate(a.id, {
      onSuccess: (r) => notifySuccess(`${r.display_phone_number}: datos actualizados desde Meta.`),
      onError: (e) => notifyError(e, 'Meta no respondió'),
    });

  const showTemplates = (a: WaAccount) => {
    setTemplatesFor(a.id);
    document.getElementById('wa-templates')?.scrollIntoView({ behavior: 'smooth' });
  };

  // En connection_lost la sesión se reconecta sola: confirmar antes de borrar la vinculación.
  const openQr = async (a: WaAccount) => {
    if (a.status_reason === 'connection_lost') {
      const ok = await confirmAction({
        title: 'Volver a vincular',
        message:
          'Se borra la vinculación actual y hay que escanear otro QR. Si esperás, WhatsApp se reconecta sola.',
        confirmLabel: 'Volver a vincular',
        danger: true,
      });
      if (!ok) return;
    }
    setDialog({ kind: 'qr', account: a });
  };

  // Deshabilitado con data-disabled: un boton disabled no dispara el tooltip con el motivo.
  const gated = (label: string, kind: 'signup' | 'own-app' | 'qr', primary: boolean) => (
    <Tooltip label={planReason} multiline w={260} withArrow disabled={!waLock.locked}>
      <Button
        variant={primary ? 'filled' : 'default'}
        leftSection={kind === 'qr' ? <IconQrcode size={18} /> : <IconBrandWhatsapp size={18} />}
        data-disabled={waLock.locked || undefined}
        onClick={(e) => (waLock.locked ? e.preventDefault() : setDialog({ kind }))}
      >
        {label}
      </Button>
    </Tooltip>
  );

  return (
    <>
      <PageHeader
        title="WhatsApp"
        description="Números de WhatsApp Business conectados por la Cloud API de Meta. Cada uno tiene un agente por defecto y reglas por contacto; responde texto y notas de voz."
        actions={
          <>
            {support && (
              <Button
                variant="default"
                leftSection={<IconPlus size={18} />}
                onClick={() => setDialog({ kind: 'manual' })}
              >
                Alta manual
              </Button>
            )}
            {config.data?.enabled && gated('Conectar WhatsApp', 'signup', false)}
            {config.data?.qr && !qrLock.locked && gated('Conectar por QR (no oficial)', 'qr', false)}
            {gated('Conectar con mi app de Meta', 'own-app', true)}
          </>
        }
      />
      <PlanAlert feature="whatsapp" what="WhatsApp" mb="md" />
      <Card>
        <QueryState query={accounts}>
          {(rows) =>
            rows.length === 0 ? (
              <EmptyState>
                No hay números de WhatsApp. Usá "Conectar con mi app de Meta" para conectar uno propio.
              </EmptyState>
            ) : (
              <Table.ScrollContainer minWidth={support ? 1080 : 960}>
                <Table>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Número</Table.Th>
                      <Table.Th>Agente</Table.Th>
                      <Table.Th>Estado</Table.Th>
                      <Table.Th>Calidad</Table.Th>
                      {support && <Table.Th>Token</Table.Th>}
                      <Table.Th>Alta</Table.Th>
                      <Table.Th />
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {rows.map((a) => (
                      <Table.Tr key={a.id}>
                        <Table.Td>
                          <Text size="sm" className="mono">
                            {a.display_phone_number || 'Sin vincular'}
                          </Text>
                          {a.name && <Text size="xs">{a.name}</Text>}
                          {support && (
                            <Text size="xs" c="dimmed" className="mono">
                              ID {a.phone_number_id}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <WaAgentSelect account={a} />
                        </Table.Td>
                        <Table.Td>
                          <StatusCell account={a} />
                          {a.source === 'own_app' ? (
                            <Badge color="blue" variant="light" mt={4}>
                              App propia
                            </Badge>
                          ) : a.source === 'qr' ? (
                            <Badge color="yellow" variant="light" mt={4}>
                              No oficial
                            </Badge>
                          ) : (
                            <Text size="xs" c="dimmed" mt={2}>
                              {WA_SOURCE[a.source ?? 'manual'] ?? a.source}
                            </Text>
                          )}
                        </Table.Td>
                        <Table.Td>
                          <QualityCell account={a} />
                        </Table.Td>
                        {support && (
                          <Table.Td>
                            <Badge color="gray">{a.has_token ? 'Propio' : 'Global'}</Badge>
                          </Table.Td>
                        )}
                        <Table.Td style={{ whiteSpace: 'nowrap' }}>{formatDate(a.created_at)}</Table.Td>
                        <Table.Td>
                          <Group justify="flex-end" wrap="nowrap">
                            <Menu position="bottom-end" withinPortal>
                              <Menu.Target>
                                <ActionIcon
                                  variant="subtle"
                                  color="gray"
                                  aria-label={`Acciones de ${a.display_phone_number || a.name || 'la cuenta'}`}
                                >
                                  <IconDots size={16} />
                                </ActionIcon>
                              </Menu.Target>
                              <Menu.Dropdown>
                                <Menu.Item
                                  leftSection={<IconRoute size={16} />}
                                  disabled={a.attendance === 'owner'}
                                  title={
                                    a.attendance === 'owner'
                                      ? 'En modo Dueño los mensajes no se rutean: los atiende el dueño'
                                      : undefined
                                  }
                                  onClick={() => setDialog({ kind: 'routes', account: a })}
                                >
                                  {a.attendance === 'owner'
                                    ? 'Ruteo por contacto (no aplica en Dueño)'
                                    : 'Ruteo por contacto'}
                                </Menu.Item>
                                <Menu.Divider />
                                {a.source === 'qr' && a.status === 'pending' && (
                                  <Menu.Item
                                    leftSection={<IconQrcode size={16} />}
                                    onClick={() => void openQr(a)}
                                  >
                                    Ver QR
                                  </Menu.Item>
                                )}
                                {a.source === 'qr' && a.status === 'disconnected' && (
                                  <Menu.Item
                                    leftSection={<IconQrcode size={16} />}
                                    onClick={() => void openQr(a)}
                                  >
                                    Volver a vincular
                                  </Menu.Item>
                                )}
                                {a.source === 'qr' && config.data?.qr_calls && canArchive && (
                                  <Menu.Item
                                    leftSection={<IconPhone size={16} />}
                                    onClick={() => setDialog({ kind: 'qr-calls', account: a })}
                                  >
                                    Llamadas {a.answer_calls ? '(atiende el agente)' : '(apagadas)'}
                                  </Menu.Item>
                                )}
                                {a.source === 'own_app' && (
                                  <>
                                    <Menu.Item
                                      leftSection={<IconLink size={16} />}
                                      onClick={() => setDialog({ kind: 'webhook', account: a })}
                                    >
                                      Datos del webhook
                                    </Menu.Item>
                                    <Menu.Item
                                      leftSection={<IconKey size={16} />}
                                      onClick={() => setDialog({ kind: 'own-app-update', account: a })}
                                    >
                                      Actualizar token
                                    </Menu.Item>
                                  </>
                                )}
                                {canManage(a) && (
                                  <>
                                    <Menu.Item
                                      leftSection={<IconTemplate size={16} />}
                                      onClick={() => showTemplates(a)}
                                    >
                                      Plantillas
                                    </Menu.Item>
                                    <Menu.Item
                                      leftSection={<IconRepeat size={16} />}
                                      disabled={a.status === 'disconnected'}
                                      onClick={() => setDialog({ kind: 'register', account: a })}
                                    >
                                      {a.source === 'own_app'
                                        ? 'Reintentar suscripción'
                                        : 'Reintentar registro'}
                                    </Menu.Item>
                                    <Menu.Item
                                      leftSection={<IconRefresh size={16} />}
                                      disabled={a.status === 'disconnected'}
                                      onClick={() => doRefresh(a)}
                                    >
                                      Releer datos de Meta
                                    </Menu.Item>
                                  </>
                                )}
                                {support && (
                                  <Menu.Item
                                    leftSection={<IconPencil size={16} />}
                                    onClick={() => setDialog({ kind: 'edit', account: a })}
                                  >
                                    Editar
                                  </Menu.Item>
                                )}
                                {(canManage(a) || a.source === 'qr') && <Menu.Divider />}
                                {a.active ? (
                                  <Menu.Item
                                    color="red"
                                    leftSection={<IconPlayerPause size={16} />}
                                    onClick={() => void doDeactivate(a)}
                                  >
                                    Desactivar
                                  </Menu.Item>
                                ) : (
                                  <Menu.Item
                                    leftSection={<IconPlayerPlay size={16} />}
                                    onClick={() => doActivate(a)}
                                  >
                                    Activar
                                  </Menu.Item>
                                )}
                                {canArchive && (
                                  <>
                                    <Menu.Divider />
                                    <Menu.Item
                                      color="red"
                                      leftSection={<IconArchive size={16} />}
                                      onClick={() => void doArchive(a)}
                                    >
                                      Archivar
                                    </Menu.Item>
                                  </>
                                )}
                              </Menu.Dropdown>
                            </Menu>
                          </Group>
                        </Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            )
          }
        </QueryState>
        <Text size="xs" c="dimmed" mt="md">
          Meta le cobra los mensajes a la cuenta de WhatsApp Business del número: el medio de pago se carga en{' '}
          <Anchor href={WA_MANAGER_URL} target="_blank" rel="noopener noreferrer" inherit>
            WhatsApp Manager
          </Anchor>
          .
        </Text>
      </Card>
      {manageable.length > 0 && (
        <TemplatesCard accounts={manageable} accountId={templatesAccount} onSelect={setTemplatesFor} />
      )}
      {dialog?.kind === 'signup' && config.data && (
        <SignupModal config={config.data} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'qr' && config.data && (
        <QrModal account={dialog.account} config={config.data} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'own-app' && <OwnAppModal onClose={() => setDialog(null)} />}
      {dialog?.kind === 'own-app-update' && (
        <OwnAppModal account={dialog.account} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'webhook' && (
        <WebhookDataModal account={dialog.account} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'manual' && <NewWaAccountModal onClose={() => setDialog(null)} />}
      {dialog?.kind === 'edit' && (
        <EditWaAccountModal account={dialog.account} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'qr-calls' && (
        <QrCallsModal account={dialog.account} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'routes' && (
        <WaRoutesModal account={dialog.account} onClose={() => setDialog(null)} />
      )}
      {dialog?.kind === 'register' && (
        <RegisterModal account={dialog.account} onClose={() => setDialog(null)} />
      )}
    </>
  );
}
