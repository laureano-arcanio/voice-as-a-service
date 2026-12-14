import {
  ActionIcon,
  Badge,
  Button,
  Card,
  ColorSwatch,
  Group,
  Stack,
  Table,
  Text,
  Title,
  Tooltip,
} from '@mantine/core';
import { IconPencil, IconPhone, IconPlus, IconTrash } from '@tabler/icons-react';
import { useState } from 'react';
import type { TeamMember } from '@/api/types';
import { Dash } from '@/components/Badges';
import { confirmAction } from '@/components/confirm';
import { PageHeader } from '@/components/PageHeader';
import { PlanGate } from '@/components/PlanGate';
import { EmptyState, QueryState } from '@/components/QueryState';
import { notifyError, notifySuccess } from '@/lib/notify';
import { usePlanFeatures } from '@/features/billing/features';
import { useIsClientAdmin } from '@/features/auth/useIsClientAdmin';
import { formatDateTime } from '@/lib/format';
import type { TeamPresence } from '@/features/phone/types';
import { type AreaRow, useAreas, useDeleteArea, useDeleteMember, useMemberPresence, useTeam } from './api';
import { AreaModal } from './AreaModal';
import { IpPhoneModal } from './IpPhoneModal';
import { areaStatus, ipPhoneStatus } from './labels';
import { MemberModal } from './MemberModal';
import { scheduleLabel } from './schedule';

type Dialog =
  | { kind: 'member'; member: TeamMember | null }
  | { kind: 'area'; area: AreaRow | null }
  | { kind: 'ip-phone'; member: TeamMember }
  | null;

/** Punto de disponibilidad en el panel: verde Disponible, amarillo en una llamada, gris no. Sin usuario, raya. */
function PresenceDot({ presence }: { presence: TeamPresence | undefined }) {
  if (!presence) return <Dash />;
  const state = presence.busy
    ? { color: 'var(--mantine-color-yellow-6)', label: 'En una llamada' }
    : presence.available
      ? { color: 'var(--mantine-color-green-6)', label: 'Disponible' }
      : { color: 'var(--mantine-color-gray-5)', label: 'No disponible' };
  return (
    <Group gap={6} wrap="nowrap">
      <ColorSwatch color={state.color} size={10} withShadow={false} aria-hidden />
      <Text size="sm" c="dimmed">
        {state.label}
      </Text>
    </Group>
  );
}

/** Equipo del cliente y areas de derivacion: a quien pasa el agente una llamada o un chat. */
export function TeamPage() {
  const team = useTeam();
  const areas = useAreas();
  const isClientAdmin = useIsClientAdmin();
  const deleteMember = useDeleteMember();
  const deleteArea = useDeleteArea();
  const [dialog, setDialog] = useState<Dialog>(null);
  // Quién está Disponible en el panel: solo cuenta con llamadas directas.
  const directCalls = usePlanFeatures().data?.features?.direct_calls?.enabled === true;
  const presence = useMemberPresence(directCalls);
  const byUser = new Map((presence.data ?? []).map((p) => [p.user_id, p]));

  const members = team.data ?? [];

  const removeMember = async (m: TeamMember) => {
    const inAreas = (areas.data ?? []).filter((a) => a.member_ids.includes(m.id)).map((a) => a.name);
    const ok = await confirmAction({
      title: `¿Borrar a ${m.name}?`,
      message: m.user_id
        ? `Sale del equipo y se borra su acceso al panel: no puede volver a ingresar. El historial de llamadas se conserva.${inAreas.length ? ` También sale de ${inAreas.length === 1 ? 'el área' : 'las áreas'} ${inAreas.join(', ')}.` : ''}`
        : inAreas.length
          ? `Sale ${inAreas.length === 1 ? 'del área' : 'de las áreas'} ${inAreas.join(', ')} y no recibe más derivaciones. El historial se conserva.`
          : 'No recibe más derivaciones. El historial se conserva.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (ok)
      deleteMember.mutate(m.id, {
        onSuccess: () => notifySuccess(`${m.name} salió del equipo.`),
        onError: (e) => notifyError(e, 'No se pudo borrar'),
      });
  };

  const removeArea = async (a: AreaRow) => {
    const ok = await confirmAction({
      title: `¿Borrar el área ${a.name}?`,
      message: 'El agente ya no puede derivar a esta área. Las personas siguen en el equipo.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (ok)
      deleteArea.mutate(a.id, {
        onSuccess: () => notifySuccess('Área borrada.'),
        onError: (e) => notifyError(e, 'No se pudo borrar'),
      });
  };

  const addButton = (label: string, onClick: () => void, primary = false) => (
    <Button variant={primary ? 'filled' : 'default'} leftSection={<IconPlus size={18} />} onClick={onClick}>
      {label}
    </Button>
  );

  return (
    <Stack gap="md">
      <PageHeader
        title="Tu equipo"
        description="Las personas a las que el agente les pasa una llamada o un chat, agrupadas en áreas con su horario."
      />

      <PlanGate feature="team" what="el equipo para derivar llamadas y chats">
        <Stack gap="md">
          <Card>
            <Group justify="space-between" mb="sm" gap="sm">
              <Title order={4}>Personas</Title>
              {isClientAdmin && addButton('Agregar persona', () => setDialog({ kind: 'member', member: null }))}
            </Group>
            <QueryState query={team}>
              {(rows) =>
                rows.length === 0 ? (
                  <EmptyState>
                    Todavía no hay personas en el equipo. Agregá a quienes atienden las derivaciones, con su
                    teléfono o teléfono IP para pasarles llamadas o con acceso al panel para que atiendan desde ahí.
                  </EmptyState>
                ) : (
                  <Table.ScrollContainer minWidth={780}>
                    <Table>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Nombre</Table.Th>
                          <Table.Th>Email</Table.Th>
                          <Table.Th>Rol</Table.Th>
                          <Table.Th>Teléfono</Table.Th>
                          <Table.Th>Teléfono IP</Table.Th>
                          <Table.Th>Estado</Table.Th>
                          <Table.Th>Acceso al panel</Table.Th>
                          {directCalls && <Table.Th>En el panel</Table.Th>}
                          <Table.Th />
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {rows.map((m) => (
                          <Table.Tr key={m.id}>
                            <Table.Td fw={600}>{m.name}</Table.Td>
                            <Table.Td>{m.email ?? <Dash />}</Table.Td>
                            <Table.Td>
                              {m.user_id ? (
                                <Badge color={m.role === 'admin' ? 'blue' : 'gray'}>
                                  {m.role === 'admin' ? 'Admin' : 'Usuario'}
                                </Badge>
                              ) : (
                                <Dash />
                              )}
                            </Table.Td>
                            <Table.Td className="mono" style={{ whiteSpace: 'nowrap' }}>
                              {m.phone ?? <Dash />}
                            </Table.Td>
                            <Table.Td>
                              {m.ip_phone ? (
                                <Tooltip label={`Usuario ${m.ip_phone.user}`} withArrow>
                                  <Badge color={ipPhoneStatus(m.ip_phone).color}>
                                    {ipPhoneStatus(m.ip_phone).label}
                                  </Badge>
                                </Tooltip>
                              ) : (
                                <Dash />
                              )}
                            </Table.Td>
                            <Table.Td>
                              <Group gap={6} wrap="nowrap">
                                <Badge color={m.active ? 'green' : 'gray'}>
                                  {m.active ? 'Activa' : 'Inactiva'}
                                </Badge>
                                {m.whatsapp_notify && <Badge color="blue">Recibe WhatsApp</Badge>}
                              </Group>
                            </Table.Td>
                            <Table.Td>
                              {m.user_id && m.panel_access ? (
                                m.last_login_at ? (
                                  <Text size="sm">{formatDateTime(m.last_login_at)}</Text>
                                ) : (
                                  <Badge color="yellow">Nunca entró</Badge>
                                )
                              ) : (
                                <Badge color="gray">Sin acceso</Badge>
                              )}
                            </Table.Td>
                            {directCalls && (
                              <Table.Td>
                                <PresenceDot presence={m.user_id ? byUser.get(m.user_id) : undefined} />
                              </Table.Td>
                            )}
                            {isClientAdmin && (
                            <Table.Td>
                              <Group gap={4} justify="flex-end" wrap="nowrap">
                                <Tooltip label="Editar" withArrow>
                                  <ActionIcon
                                    variant="subtle"
                                    color="gray"
                                    aria-label={`Editar a ${m.name}`}
                                    onClick={() => setDialog({ kind: 'member', member: m })}
                                  >
                                    <IconPencil size={16} />
                                  </ActionIcon>
                                </Tooltip>
                                <Tooltip label="Teléfono IP" withArrow>
                                  <ActionIcon
                                    variant="subtle"
                                    color="gray"
                                    aria-label={`Teléfono IP de ${m.name}`}
                                    onClick={() => setDialog({ kind: 'ip-phone', member: m })}
                                  >
                                    <IconPhone size={16} />
                                  </ActionIcon>
                                </Tooltip>
                                <Tooltip label="Borrar" withArrow>
                                  <ActionIcon
                                    variant="subtle"
                                    color="red"
                                    aria-label={`Borrar a ${m.name}`}
                                    onClick={() => void removeMember(m)}
                                  >
                                    <IconTrash size={16} />
                                  </ActionIcon>
                                </Tooltip>
                              </Group>
                            </Table.Td>
                            )}
                          </Table.Tr>
                        ))}
                      </Table.Tbody>
                    </Table>
                  </Table.ScrollContainer>
                )
              }
            </QueryState>
          </Card>

          <Card>
            <Group justify="space-between" mb="sm" gap="sm">
              <Title order={4}>Áreas</Title>
              {isClientAdmin && addButton('Crear área', () => setDialog({ kind: 'area', area: null }), true)}
            </Group>
            <Text size="sm" c="dimmed" mb="sm">
              El agente elige el área por lo que atiende y llama a sus personas en orden, dentro de su
              horario. Si nadie atiende, pasa a otra área o toma el mensaje. Un área puede, en cambio, solo
              avisar por WhatsApp.
            </Text>
            <QueryState query={areas}>
              {(rows) =>
                rows.length === 0 ? (
                  <EmptyState>
                    Todavía no hay áreas. Creá una (por ejemplo, Ventas) con las personas que la atienden y su
                    horario.
                  </EmptyState>
                ) : (
                  <Table.ScrollContainer minWidth={720}>
                    <Table>
                      <Table.Thead>
                        <Table.Tr>
                          <Table.Th>Área</Table.Th>
                          <Table.Th>Personas</Table.Th>
                          <Table.Th>Horario</Table.Th>
                          <Table.Th>Estado</Table.Th>
                          <Table.Th />
                        </Table.Tr>
                      </Table.Thead>
                      <Table.Tbody>
                        {rows.map((a) => {
                          const status = areaStatus(a);
                          const names = a.member_ids
                            .map((id) => members.find((m) => m.id === id)?.name)
                            .filter(Boolean);
                          return (
                            <Table.Tr key={a.id}>
                              <Table.Td>
                                <Group gap={6} wrap="nowrap">
                                  <Text size="sm" fw={600}>
                                    {a.name}
                                  </Text>
                                  {a.delivery === 'whatsapp' && (
                                    <Badge color="blue">Solo aviso por WhatsApp</Badge>
                                  )}
                                  {a.connect_on_answer && (
                                    <Text size="xs" c="dimmed" style={{ whiteSpace: 'nowrap' }}>
                                      · conecta al atender
                                    </Text>
                                  )}
                                </Group>
                                {a.description && (
                                  <Text size="xs" c="dimmed" lineClamp={1} maw={280} title={a.description}>
                                    {a.description}
                                  </Text>
                                )}
                              </Table.Td>
                              <Table.Td>
                                {names.length ? <Text size="sm">{names.join(', ')}</Text> : <Dash />}
                              </Table.Td>
                              <Table.Td>
                                <Text size="sm" maw={300}>
                                  {scheduleLabel(a.schedule_text)}
                                </Text>
                              </Table.Td>
                              <Table.Td>
                                <Badge color={status.color}>{status.label}</Badge>
                              </Table.Td>
                              <Table.Td>
                                {isClientAdmin && (
                                <Group gap={4} justify="flex-end" wrap="nowrap">
                                  <Tooltip label="Editar" withArrow>
                                    <ActionIcon
                                      variant="subtle"
                                      color="gray"
                                      aria-label={`Editar el área ${a.name}`}
                                      onClick={() => setDialog({ kind: 'area', area: a })}
                                    >
                                      <IconPencil size={16} />
                                    </ActionIcon>
                                  </Tooltip>
                                  <Tooltip label="Borrar" withArrow>
                                    <ActionIcon
                                      variant="subtle"
                                      color="red"
                                      aria-label={`Borrar el área ${a.name}`}
                                      onClick={() => void removeArea(a)}
                                    >
                                      <IconTrash size={16} />
                                    </ActionIcon>
                                  </Tooltip>
                                </Group>
                                )}
                              </Table.Td>
                            </Table.Tr>
                          );
                        })}
                      </Table.Tbody>
                    </Table>
                  </Table.ScrollContainer>
                )
              }
            </QueryState>
          </Card>
        </Stack>
      </PlanGate>

      {isClientAdmin && dialog?.kind === 'member' && (
        <MemberModal
          key={dialog.member?.id ?? 'new'}
          member={dialog.member}
          onClose={() => setDialog(null)}
        />
      )}
      {isClientAdmin && dialog?.kind === 'area' && (
        <AreaModal
          key={dialog.area?.id ?? 'new'}
          area={dialog.area}
          members={members}
          areas={areas.data ?? []}
          onClose={() => setDialog(null)}
        />
      )}
      {isClientAdmin && dialog?.kind === 'ip-phone' && (
        <IpPhoneModal key={dialog.member.id} member={dialog.member} onClose={() => setDialog(null)} />
      )}
    </Stack>
  );
}
