import {
  Alert,
  Button,
  Code,
  Group,
  Loader,
  Modal,
  Stack,
  Tabs,
  Text,
  TextInput,
} from '@mantine/core';
import { useQueryClient } from '@tanstack/react-query';
import { IconAlertTriangle, IconCheck } from '@tabler/icons-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { errorMessage } from '@/api/errors';
import type { WaAccount } from '@/api/types';
import { CopyIcon } from '@/components/Copy';
import { ModalSelect } from '@/components/ModalDropdown';
import { useAgents } from '@/features/agents/api';
import {
  useCreateWaQrAccount,
  useRenewWaQr,
  useWaQrPairingCode,
  useWaQrState,
  waKeys,
} from './api';
import { waStatusReason } from './labels';

const PHONE = /^\d{8,15}$/;

/** Aviso de términos y riesgo de bloqueo (canal no oficial). */
function TermsAlert() {
  return (
    <Alert color="yellow" icon={<IconAlertTriangle size={18} />} title="Canal no oficial" p="sm">
      <Text size="sm">
        WhatsApp puede bloquear el número sin apelación. Usá solo un número de prueba descartable: no el de
        Atentina ni el de un cliente.
      </Text>
    </Alert>
  );
}

/** Código de vinculación con el guion que muestra WhatsApp: XXXX-XXXX. */
function pairingCodeText(code: string): string {
  return code.length === 8 ? `${code.slice(0, 4)}-${code.slice(4)}` : code;
}

/** Alta de la cuenta QR: agente y nombre. Después se muestra el QR para vincular. */
function QrCreateForm({ onCreated }: { onCreated: (a: WaAccount) => void }) {
  const agents = useAgents(undefined, false);
  const create = useCreateWaQrAccount();
  const [agentId, setAgentId] = useState<string | null>(null);
  const [name, setName] = useState('');
  const [error, setError] = useState<string | null>(null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (!agentId) return;
    setError(null);
    create.mutate(
      { agent_id: agentId, name: name.trim(), client_id: null },
      {
        onSuccess: onCreated,
        onError: (err) => setError(errorMessage(err)),
      },
    );
  };

  return (
    <form onSubmit={submit}>
      <Stack>
        <Text size="sm">
          Se crea la cuenta y se muestra un QR (o un código) para vincular el número desde el teléfono.
          Los mensajes entrantes los responde el agente elegido.
        </Text>
        <ModalSelect
          label="Agente que responde"
          placeholder="Elegí el agente"
          data={(agents.data ?? []).map((a) => ({ value: a.id, label: a.name }))}
          value={agentId}
          onChange={setAgentId}
          searchable
          autoComplete="off"
          nothingFoundMessage="Sin agentes"
          disabled={create.isPending}
        />
        <TextInput
          label="Nombre (opcional)"
          placeholder="Ventas"
          description="Para reconocer la cuenta en la lista."
          value={name}
          onChange={(e) => setName(e.currentTarget.value)}
          maxLength={128}
          autoComplete="off"
          disabled={create.isPending}
        />
        {error && (
          <Alert color="red" icon={<IconAlertTriangle size={18} />} title="No se creó la cuenta">
            <Text size="sm">{error}</Text>
          </Alert>
        )}
        <Group justify="flex-end">
          <Button type="submit" loading={create.isPending} disabled={!agentId}>
            Generar QR
          </Button>
        </Group>
      </Stack>
    </form>
  );
}

/** QR o código de una cuenta ya creada, con polling cada 2 s hasta que conecta. */
function QrLink({ account, onClose }: { account: WaAccount; onClose: () => void }) {
  const qc = useQueryClient();
  const state = useWaQrState(account.id);
  const renew = useRenewWaQr();
  const pairing = useWaQrPairingCode();
  const [tab, setTab] = useState<string | null>('qr');
  const [phone, setPhone] = useState('');
  const [pairingCode, setPairingCode] = useState<string | null>(null);
  const [pairError, setPairError] = useState<string | null>(null);
  const [renewError, setRenewError] = useState<string | null>(null);
  const prevStatus = useRef<string | undefined>(undefined);
  const data = state.data;
  const status = data?.status;
  const code = pairingCode ?? data?.pairing_code ?? null;
  const phoneDigits = phone.trim();
  const phoneInvalid = phoneDigits.length > 0 && !PHONE.test(phoneDigits);

  // Cada cambio de estado (pendiente, conectado, desconectado) refresca la tabla.
  useEffect(() => {
    if (!status || status === prevStatus.current) return;
    prevStatus.current = status;
    void qc.invalidateQueries({ queryKey: waKeys.list });
  }, [status, qc]);

  const doRenew = () => {
    setRenewError(null);
    setPairingCode(null);
    setPairError(null);
    renew.mutate(account.id, { onError: (e) => setRenewError(errorMessage(e)) });
  };

  const askCode = () => {
    if (!PHONE.test(phoneDigits)) return;
    setPairError(null);
    pairing.mutate(
      { id: account.id, phone: phoneDigits },
      {
        onSuccess: (r) => setPairingCode(r.code),
        onError: (e) => setPairError(errorMessage(e)),
      },
    );
  };

  if (status === 'connected') {
    return (
      <Stack>
        <Alert color="green" icon={<IconCheck size={18} />} title="Número conectado">
          {data?.phone ? `+${data.phone}` : account.display_phone_number || 'El número'} ya recibe
          mensajes{account.agent_name ? `; lo atiende ${account.agent_name}.` : '.'}
        </Alert>
        <Text size="sm" c="dimmed">
          Podés escribir desde otro celular para probar. Si se desvincula desde el teléfono, volvé a
          vincularlo desde el menú de la fila.
        </Text>
        <Group justify="flex-end">
          <Button onClick={onClose}>Listo</Button>
        </Group>
      </Stack>
    );
  }

  const failure = state.isError
    ? errorMessage(state.error)
    : status === 'disconnected'
      ? (waStatusReason(data?.reason, 'qr') ?? 'La vinculación no está activa.')
      : null;

  if (failure) {
    return (
      <Stack>
        <Alert color="yellow" icon={<IconAlertTriangle size={18} />} title="No está vinculado">
          <Text size="sm">{failure}</Text>
        </Alert>
        {renewError && (
          <Alert color="red" icon={<IconAlertTriangle size={18} />}>
            <Text size="sm">{renewError}</Text>
          </Alert>
        )}
        <Text size="sm" c="dimmed">
          Generá otro QR para volver a intentar con este número o con uno distinto.
        </Text>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose} disabled={renew.isPending}>
            Cerrar
          </Button>
          <Button onClick={doRenew} loading={renew.isPending}>
            Generar otro
          </Button>
        </Group>
      </Stack>
    );
  }

  return (
    <Stack>
      {renewError && (
        <Alert color="red" icon={<IconAlertTriangle size={18} />}>
          <Text size="sm">{renewError}</Text>
        </Alert>
      )}
      <Tabs value={tab} onChange={setTab}>
        <Tabs.List>
          <Tabs.Tab value="qr">Con QR</Tabs.Tab>
          <Tabs.Tab value="code">Con código</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="qr" pt="md">
          <Stack align="flex-start">
            {status === 'qr' && data?.qr_png ? (
              <img
                src={data.qr_png}
                alt="Código QR de WhatsApp"
                width={280}
                height={280}
                style={{ display: 'block', border: '1px solid var(--app-line)', borderRadius: 12 }}
              />
            ) : (
              <Stack gap="xs" align="center">
                <Loader size="sm" />
                <Text size="sm" c="dimmed">
                  Generando el QR…
                </Text>
              </Stack>
            )}
            <Text size="sm">
              En WhatsApp del teléfono: Dispositivos vinculados → Vincular un dispositivo → escaneá este
              código.
            </Text>
          </Stack>
        </Tabs.Panel>
        <Tabs.Panel value="code" pt="md">
          <Stack>
            <Text size="sm">
              En WhatsApp del teléfono: Dispositivos vinculados → Vincular con número de teléfono.
            </Text>
            <TextInput
              label="Teléfono del número a vincular"
              description="Con código de país y sin +. Ejemplo: 5491155551234."
              placeholder="5491155551234"
              classNames={{ input: 'mono' }}
              inputMode="numeric"
              autoComplete="off"
              value={phone}
              onChange={(e) => setPhone(e.currentTarget.value.trim())}
              error={phoneInvalid ? 'Solo dígitos, entre 8 y 15' : null}
            />
            <Group>
              <Button
                variant="default"
                onClick={askCode}
                loading={pairing.isPending}
                disabled={!PHONE.test(phoneDigits)}
              >
                Pedir código
              </Button>
            </Group>
            {code && (
              <Stack gap={4}>
                <Text size="sm" fw={500}>
                  Código de vinculación
                </Text>
                <Group gap={4} wrap="nowrap">
                  <Code
                    block
                    style={{ flex: 1, fontSize: 22, textAlign: 'center', letterSpacing: '0.08em' }}
                  >
                    {pairingCodeText(code)}
                  </Code>
                  <CopyIcon value={pairingCodeText(code)} label="Copiar código" />
                </Group>
                <Text size="xs" c="dimmed">
                  Ingresalo en el teléfono. El código y el QR vencen: si WhatsApp lo rechaza, generá otro.
                </Text>
              </Stack>
            )}
            {pairError && (
              <Alert color="red" icon={<IconAlertTriangle size={18} />}>
                <Text size="sm">{pairError}</Text>
              </Alert>
            )}
          </Stack>
        </Tabs.Panel>
      </Tabs>
    </Stack>
  );
}

/** Conectar un número por QR o código de 8 caracteres (canal no oficial). Con `account` reabre la
 * vinculación de una cuenta ya creada; sin ella, primero pide agente y nombre. */
export function QrModal({ account, onClose }: { account?: WaAccount; onClose: () => void }) {
  const [created, setCreated] = useState<WaAccount | null>(null);
  const current = account ?? created;
  return (
    <Modal opened onClose={onClose} title="Conectar por QR (no oficial)" size="lg">
      <Stack>
        <TermsAlert />
        {current ? (
          <QrLink account={current} onClose={onClose} />
        ) : (
          <QrCreateForm onCreated={setCreated} />
        )}
      </Stack>
    </Modal>
  );
}
