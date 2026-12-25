import {
  Alert,
  Button,
  Checkbox,
  Group,
  Modal,
  PasswordInput,
  Stack,
  Switch,
  TextInput,
} from '@mantine/core';
import { IconAlertTriangle } from '@tabler/icons-react';
import { useForm } from '@mantine/form';
import { useState } from 'react';
import type { WaAccount, WaAccountPatch } from '@/api/types';
import { ModalSelect } from '@/components/ModalDropdown';
import { useAgents } from '@/features/agents/api';
import { notifyError, notifySuccess } from '@/lib/notify';
import { useCreateWaAccount, useUpdateWaAccount } from './api';
import { WA_ATTENDANCE } from './labels';

const TOKEN_HELP =
  'Vacío: el del system user de nuestro portafolio (WA_ACCESS_TOKEN). Uno propio solo para números de otro portafolio. No se vuelve a mostrar.';

function agentOptions(agents: { id: string; name: string }[] | undefined, current?: WaAccount) {
  const data = (agents ?? []).map((a) => ({ value: a.id, label: a.name }));
  // El agente actual puede estar archivado: se sigue mostrando.
  if (current && !data.some((o) => o.value === current.agent_id)) {
    data.push({ value: current.agent_id, label: `${current.agent_name ?? 'Agente'} (archivado)` });
  }
  return data;
}

/** Alta manual (soporte): numeros de nuestra WABA, en el cliente activo. Los IDs salen de Meta (WhatsApp → Configuración de la API). */
export function NewWaAccountModal({ onClose }: { onClose: () => void }) {
  const create = useCreateWaAccount();
  const form = useForm({
    initialValues: {
      agent_id: '',
      phone_number_id: '',
      waba_id: '',
      display_phone_number: '',
      name: '',
      access_token: '',
      attendance: 'agent' as 'agent' | 'owner',
    },
    validate: {
      agent_id: (v) => (v ? null : 'Elegí el agente'),
      phone_number_id: (v) => (/^\d{1,32}$/.test(v.trim()) ? null : 'Solo dígitos (el ID de Meta)'),
      waba_id: (v) => (v.trim() ? null : 'Requerido'),
      display_phone_number: (v) => (v.trim() ? null : 'Requerido'),
    },
  });
  const agents = useAgents(undefined, false);

  return (
    <Modal opened onClose={onClose} title="Alta manual de un número de WhatsApp" size="lg">
      <form
        onSubmit={form.onSubmit((v) =>
          create.mutate(
            {
              agent_id: v.agent_id,
              phone_number_id: v.phone_number_id.trim(),
              waba_id: v.waba_id.trim(),
              display_phone_number: v.display_phone_number.trim(),
              name: v.name.trim(),
              access_token: v.access_token.trim() || null,
              attendance: v.attendance,
            },
            {
              onSuccess: (a) => {
                notifySuccess(`${a.display_phone_number} conectado; lo atiende ${a.agent_name}.`);
                onClose();
              },
              onError: (e) => notifyError(e, 'No se pudo conectar'),
            },
          ),
        )}
      >
        <Stack>
          <ModalSelect
            label="Quién responde"
            description="Agente: contesta la IA. Dueño: lo atendés vos desde la app o el teléfono y la IA no contesta."
            data={[
              { value: 'agent', label: WA_ATTENDANCE.agent.label },
              { value: 'owner', label: WA_ATTENDANCE.owner.label },
            ]}
            allowDeselect={false}
            data-autofocus
            {...form.getInputProps('attendance')}
          />
          <ModalSelect
            label="Agente que responde"
            description="Responde cuando el modo es Agente."
            data={agentOptions(agents.data)}
            searchable
            {...form.getInputProps('agent_id')}
          />
          <Group grow align="flex-start">
            <TextInput
              label="Phone number ID"
              description="El ID del número en Meta, no el teléfono."
              classNames={{ input: 'mono' }}
              {...form.getInputProps('phone_number_id')}
            />
            <TextInput
              label="WABA ID"
              description="Cuenta de WhatsApp Business."
              classNames={{ input: 'mono' }}
              {...form.getInputProps('waba_id')}
            />
          </Group>
          <Group grow align="flex-start">
            <TextInput
              label="Número visible"
              placeholder="+54 351 555 0000"
              {...form.getInputProps('display_phone_number')}
            />
            <TextInput label="Nombre (opcional)" maxLength={128} {...form.getInputProps('name')} />
          </Group>
          <PasswordInput
            label="Token de acceso (opcional)"
            description={TOKEN_HELP}
            autoComplete="off"
            {...form.getInputProps('access_token')}
          />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancelar
            </Button>
            <Button type="submit" loading={create.isPending}>
              Conectar
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** Agente, numero visible, nombre y token. Cliente e IDs de Meta no cambian. */
export function EditWaAccountModal({ account, onClose }: { account: WaAccount; onClose: () => void }) {
  const update = useUpdateWaAccount();
  const agents = useAgents(account.client_id, false);
  const form = useForm({
    initialValues: {
      agent_id: account.agent_id,
      display_phone_number: account.display_phone_number,
      name: account.name,
      access_token: '',
      clear_token: false,
      attendance: account.attendance,
      show_owner_messages: account.show_owner_messages ?? false,
    },
    validate: {
      agent_id: (v) => (v ? null : 'Elegí el agente'),
      display_phone_number: (v) => (v.trim() ? null : 'Requerido'),
    },
  });

  return (
    <Modal opened onClose={onClose} title={`Editar ${account.display_phone_number}`}>
      <form
        onSubmit={form.onSubmit((v) => {
          const body: WaAccountPatch = {
            agent_id: v.agent_id,
            attendance: v.attendance,
            ...(account.source === 'coexistence' || account.on_biz_app
              ? { show_owner_messages: v.show_owner_messages }
              : {}),
            display_phone_number: v.display_phone_number.trim(),
            name: v.name.trim(),
          };
          // Token: vacio no lo toca; "" en la API lo borra.
          if (v.clear_token) body.access_token = '';
          else if (v.access_token.trim()) body.access_token = v.access_token.trim();
          update.mutate(
            { id: account.id, body },
            {
              onSuccess: () => {
                notifySuccess('Número actualizado.');
                onClose();
              },
              onError: (e) => notifyError(e),
            },
          );
        })}
      >
        <Stack>
          <ModalSelect
            label="Quién responde"
            description="Agente: contesta la IA. Dueño: lo atendés vos desde la app o el teléfono y la IA no contesta."
            data={[
              { value: 'agent', label: WA_ATTENDANCE.agent.label },
              { value: 'owner', label: WA_ATTENDANCE.owner.label },
            ]}
            allowDeselect={false}
            data-autofocus
            {...form.getInputProps('attendance')}
          />
          {form.values.attendance === 'agent' && account.source === 'coexistence' && (
            <Alert color="yellow" icon={<IconAlertTriangle size={18} />}>
              En este modo no respondas desde la app: lo que escribas desde WhatsApp Business llega como un mensaje
              del dueño a la conversación y la IA también contesta.
            </Alert>
          )}
          {(account.source === 'coexistence' || account.on_biz_app) && (
            <Switch
              label="Mostrar en Mensajes lo que escribís desde la app de WhatsApp Business"
              description='Los mensajes que escribís desde la app aparecen como "Escrito desde la app". Apagado, no se ven en Mensajes.'
              {...form.getInputProps('show_owner_messages', { type: 'checkbox' })}
            />
          )}
          <ModalSelect
            label="Agente por defecto"
            description="Responde cuando el modo es Agente. Los contactos sin regla de ruteo; las conversaciones en curso siguen con su agente y el cambio vale para las nuevas."
            data={agentOptions(agents.data, account)}
            searchable
            {...form.getInputProps('agent_id')}
          />
          <TextInput label="Número visible" {...form.getInputProps('display_phone_number')} />
          <TextInput label="Nombre" maxLength={128} {...form.getInputProps('name')} />
          <PasswordInput
            label={account.has_token ? 'Reemplazar token propio' : 'Token propio (opcional)'}
            description={account.has_token ? 'Vacío: queda el que está.' : TOKEN_HELP}
            autoComplete="off"
            disabled={form.values.clear_token}
            {...form.getInputProps('access_token')}
          />
          {account.has_token && (
            <Checkbox
              label="Borrar el token propio (vuelve a WA_ACCESS_TOKEN)"
              {...form.getInputProps('clear_token', { type: 'checkbox' })}
            />
          )}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancelar
            </Button>
            <Button type="submit" loading={update.isPending}>
              Guardar
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** Cuenta QR: que el agente atienda las llamadas de voz de WhatsApp (solo Admin del cliente). */
export function QrCallsModal({ account, onClose }: { account: WaAccount; onClose: () => void }) {
  const update = useUpdateWaAccount();
  const [on, setOn] = useState(account.answer_calls ?? false);
  return (
    <Modal opened onClose={onClose} title={`Llamadas de ${account.display_phone_number}`}>
      <Stack>
        <Switch
          label="Atender llamadas"
          description="El agente atiende las llamadas de voz de WhatsApp a este número. Las que no atiende (apagado, número ocupado, sin minutos) siguen sonando en el celular."
          checked={on}
          onChange={(e) => setOn(e.currentTarget.checked)}
          data-autofocus
        />
        <Alert color="yellow" icon={<IconAlertTriangle size={18} />}>
          Cada llamada atendida gasta minutos entrantes del plan. Con WhatsApp por QR (no oficial), WhatsApp puede
          bloquear el número.
        </Alert>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancelar
          </Button>
          <Button
            loading={update.isPending}
            onClick={() =>
              update.mutate(
                { id: account.id, body: { answer_calls: on } },
                {
                  onSuccess: () => {
                    notifySuccess('Listo.');
                    onClose();
                  },
                  onError: (e) => notifyError(e),
                },
              )
            }
          >
            Guardar
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}
