import { Badge, Button, Group, Modal, Stack, Text } from '@mantine/core';
import { useState } from 'react';
import type { IpPhoneCredentials, TeamMember } from '@/api/types';
import { CopyIcon } from '@/components/Copy';
import { confirmAction } from '@/components/confirm';
import { notifyError, notifySuccess } from '@/lib/notify';
import { useProvisionIpPhone, useRemoveIpPhone } from './api';
import { ipPhoneStatus } from './labels';

/** Un dato para cargar en el equipo: rótulo a la izquierda y valor a la derecha, con copiar si hace falta. */
function Field({
  label,
  value,
  mono = false,
  copy = false,
}: {
  label: string;
  value: string;
  mono?: boolean;
  copy?: boolean;
}) {
  return (
    <Group justify="space-between" gap="xs" wrap="nowrap">
      <Text size="sm" c="dimmed">
        {label}
      </Text>
      <Group gap={4} wrap="nowrap">
        <Text size="sm" className={mono ? 'mono' : undefined} style={{ wordBreak: 'break-all' }}>
          {value}
        </Text>
        {copy && <CopyIcon value={value} label={`Copiar ${label.toLowerCase()}`} />}
      </Group>
    </Group>
  );
}

/**
 * Los datos para cargar en el teléfono IP, recién generados (docs/features/TELEFONOS_IP.md). La clave se muestra
 * una sola vez: al cerrar no se puede volver a ver, solo generar una nueva.
 */
export function IpPhoneDataModal({
  name,
  credentials,
  onClose,
}: {
  name: string;
  credentials: IpPhoneCredentials;
  onClose: () => void;
}) {
  return (
    <Modal opened onClose={onClose} title={`Teléfono IP de ${name}`} size="md">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          Cargalos en la cuenta SIP de la web del equipo. La clave se muestra una sola vez: si cerrás esta ventana no
          se puede volver a ver; si se pierde, generá una nueva.
        </Text>
        <Stack gap={6}>
          <Field label="Servidor" value={credentials.host} mono />
          <Field label="Puerto" value={String(credentials.port)} mono />
          <Field label="Transporte" value="TLS" />
          <Field label="SRTP" value={credentials.srtp === false ? 'Desactivado' : 'Activado'} />
          <Field label="Usuario" value={credentials.user} mono copy />
          <Field label="Clave" value={credentials.password} mono copy />
          <Field label="Códec" value={credentials.codec ?? 'PCMA'} />
        </Stack>
        <Text size="xs" c="dimmed">
          Solo recibe: el equipo no puede llamar. Uno que no confíe en el certificado de Let&apos;s Encrypt se
          configura sin validarlo (sigue cifrado con TLS).
        </Text>
        <Group justify="flex-end" mt="xs">
          <Button onClick={onClose}>Listo</Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/**
 * Teléfono IP de una persona: crearlo, generar una clave nueva (el equipo queda fuera de línea hasta cargarla en el
 * equipo) o quitarlo. Solo lo abre un Admin.
 */
export function IpPhoneModal({ member, onClose }: { member: TeamMember; onClose: () => void }) {
  const provision = useProvisionIpPhone();
  const remove = useRemoveIpPhone();
  const [credentials, setCredentials] = useState<IpPhoneCredentials | null>(null);
  const ip = member.ip_phone;
  const status = ip ? ipPhoneStatus(ip) : null;

  const generate = async () => {
    if (ip) {
      const ok = await confirmAction({
        title: 'Generar una clave nueva',
        message:
          'El equipo queda fuera de línea hasta que cargues la clave nueva: mientras tanto no recibe derivaciones. La clave actual no se puede volver a ver.',
        confirmLabel: 'Generar',
      });
      if (!ok) return;
    }
    provision.mutate(member.id, {
      onSuccess: setCredentials,
      onError: (e) => notifyError(e, 'No se pudo generar'),
    });
  };

  const quit = async () => {
    const ok = await confirmAction({
      title: `¿Quitar el teléfono IP de ${member.name}?`,
      message:
        'Deja de recibir las derivaciones y las entrantes que le pasen. Para volver a usarlo hay que cargarlo de nuevo, con datos nuevos.',
      confirmLabel: 'Quitar',
      danger: true,
    });
    if (!ok) return;
    remove.mutate(member.id, {
      onSuccess: () => {
        notifySuccess('Teléfono IP quitado.');
        onClose();
      },
      onError: (e) => notifyError(e, 'No se pudo quitar'),
    });
  };

  if (credentials)
    return <IpPhoneDataModal name={member.name} credentials={credentials} onClose={onClose} />;

  return (
    <Modal opened onClose={onClose} title={`Teléfono IP de ${member.name}`} size="md">
      <Stack gap="sm">
        {ip ? (
          <>
            <Group justify="space-between" gap="xs" wrap="nowrap">
              <Text size="sm" c="dimmed">
                Usuario
              </Text>
              <Group gap={4} wrap="nowrap">
                <Text size="sm" className="mono">
                  {ip.user}
                </Text>
                <CopyIcon value={ip.user} label="Copiar usuario" />
              </Group>
            </Group>
            <Group gap="xs">
              <Badge color={status!.color}>{status!.label}</Badge>
              <Text size="xs" c="dimmed">
                {ip.status === 'online'
                  ? 'El equipo está registrado y recibe las derivaciones.'
                  : ip.status === 'offline'
                    ? 'El equipo no está registrado: las derivaciones lo saltean.'
                    : 'Atentina todavía no tiene el estado del equipo.'}
              </Text>
            </Group>
            <Text size="xs" c="dimmed">
              La clave no se puede volver a ver: si se perdió, generá una nueva.
            </Text>
          </>
        ) : (
          <Text size="sm" c="dimmed">
            Un teléfono IP (Fanvil, Grandstream) se registra en Atentina y recibe las derivaciones y las entrantes de
            su número sin pasar por Anura: no ocupa una línea. Se carga a mano en la web del equipo.
          </Text>
        )}
        <Group justify="space-between" mt="xs">
          <Button
            variant={ip ? 'default' : 'filled'}
            onClick={() => void generate()}
            loading={provision.isPending}
          >
            {ip ? 'Generar clave nueva' : 'Generar datos'}
          </Button>
          {ip && (
            <Button variant="subtle" color="red" onClick={() => void quit()} loading={remove.isPending}>
              Quitar
            </Button>
          )}
        </Group>
      </Stack>
    </Modal>
  );
}
