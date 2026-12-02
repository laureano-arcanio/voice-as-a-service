import {
  Alert,
  Badge,
  Button,
  Group,
  Modal,
  NumberInput,
  PasswordInput,
  Stack,
  Switch,
  Text,
  TextInput,
} from '@mantine/core';
import { IconShieldLock } from '@tabler/icons-react';
import { useState } from 'react';
import { ModalSelect } from '@/components/ModalDropdown';
import { notifyError, notifySuccess } from '@/lib/notify';
import { useCreateInferenceServer, useUpdateInferenceServer, type InferenceServer, type ServerKind } from './api';
import { SERVER_KIND_HELP, SERVER_KIND_LABEL } from './labels';

const KINDS: ServerKind[] = ['openai_compatible', 'openrouter'];

/** Alta y edición de un servidor de inferencia. La key se manda una vez y después solo se ve `…last4`. */
export function ServerModal({ server, onClose }: { server: InferenceServer | null; onClose: () => void }) {
  const editing = server !== null;
  const create = useCreateInferenceServer();
  const update = useUpdateInferenceServer();
  const [name, setName] = useState(server?.name ?? '');
  const [kind, setKind] = useState<ServerKind>(server?.kind ?? 'openai_compatible');
  const [baseUrl, setBaseUrl] = useState(server?.kind === 'openai_compatible' ? server.base_url : '');
  const [apiKey, setApiKey] = useState('');
  const [affinity, setAffinity] = useState(server?.affinity ?? false);
  const [retries, setRetries] = useState(server?.retries ?? 0);
  const [timeoutS, setTimeoutS] = useState(server?.timeout ?? 30);
  const [enabled, setEnabled] = useState(server?.enabled ?? true);

  const needsUrl = kind === 'openai_compatible';
  const valid = !!name.trim() && (!needsUrl || !!baseUrl.trim()) && (editing || kind !== 'openrouter' || !!apiKey.trim());
  const busy = create.isPending || update.isPending;

  const done = (s: InferenceServer) => {
    notifySuccess(`Servidor "${s.name}" ${editing ? 'guardado' : 'creado'}.`);
    onClose();
  };
  const fail = (e: unknown) => notifyError(e, editing ? 'No se pudo guardar el servidor' : 'No se pudo crear el servidor');

  const submit = () => {
    if (!valid) return;
    if (editing) {
      update.mutate(
        {
          id: server.id,
          body: {
            name: name.trim(),
            ...(needsUrl ? { base_url: baseUrl.trim() } : {}),
            ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
            affinity,
            retries,
            timeout: timeoutS,
            enabled,
          },
        },
        { onSuccess: done, onError: fail },
      );
    } else {
      create.mutate(
        {
          name: name.trim(),
          kind,
          ...(needsUrl ? { base_url: baseUrl.trim() } : {}),
          ...(apiKey.trim() ? { api_key: apiKey.trim() } : {}),
          affinity,
          retries,
          timeout: timeoutS,
        },
        { onSuccess: done, onError: fail },
      );
    }
  };

  return (
    <Modal opened onClose={onClose} title={editing ? 'Editar servidor' : 'Nuevo servidor'} size="lg">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          submit();
        }}
      >
        <Stack>
          <TextInput
            label="Nombre"
            description="Para reconocerlo al dar de alta un modelo."
            placeholder="vLLM propio"
            value={name}
            onChange={(e) => setName(e.currentTarget.value)}
            maxLength={64}
            required
            data-autofocus
          />
          {editing ? (
            <Group gap="xs">
              <Text size="sm" c="dimmed">
                Tipo
              </Text>
              <Badge color="gray">{SERVER_KIND_LABEL[server.kind]}</Badge>
            </Group>
          ) : (
            <ModalSelect
              label="Tipo"
              description={SERVER_KIND_HELP[kind]}
              data={KINDS.map((k) => ({ value: k, label: SERVER_KIND_LABEL[k] }))}
              value={kind}
              onChange={(v) => v && setKind(v as ServerKind)}
              allowDeselect={false}
              required
            />
          )}
          {needsUrl && (
            <TextInput
              label="URL base"
              description="La de la API de chat completions, con /v1. Un host interno de INFERENCE_INTERNAL_HOSTS o una URL https pública (queda restringida)."
              placeholder="http://vllm-llm:8000/v1"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.currentTarget.value)}
              required
            />
          )}
          <PasswordInput
            label="API key"
            description={
              editing
                ? server.has_key
                  ? `Dejala vacía para conservar la actual (…${server.last4}).`
                  : 'Ahora usa la clave interna del servidor. Si cargás una, reemplaza a esa.'
                : kind === 'openrouter'
                  ? 'Obligatoria: la key de la cuenta de Atentina en OpenRouter.'
                  : 'Opcional: sin ella se usa la clave interna (VLLM_API_KEY).'
            }
            placeholder="sk-…"
            value={apiKey}
            onChange={(e) => setApiKey(e.currentTarget.value)}
            autoComplete="new-password"
            required={!editing && kind === 'openrouter'}
          />
          <Group grow align="flex-start">
            <NumberInput
              label="Reintentos"
              description="Del SDK, ante un error de red."
              value={retries}
              onChange={(v) => setRetries(typeof v === 'number' ? v : 0)}
              min={0}
              max={5}
              allowDecimal={false}
            />
            <NumberInput
              label="Tiempo máximo (s)"
              value={timeoutS}
              onChange={(v) => setTimeoutS(typeof v === 'number' ? v : 30)}
              min={1}
              max={120}
            />
          </Group>
          <Switch
            label="Afinidad del balanceador"
            description="Manda el id de la conversación (X-Atentina-Conversation-Id); solo el balanceador propio lo usa."
            checked={affinity}
            onChange={(e) => setAffinity(e.currentTarget.checked)}
          />
          {editing && (
            <Switch
              label="Habilitado"
              description="Deshabilitado, sus modelos dejan de contestar (el predeterminado no se puede deshabilitar)."
              checked={enabled}
              onChange={(e) => setEnabled(e.currentTarget.checked)}
            />
          )}
          <Alert color="yellow" icon={<IconShieldLock size={18} />} title="Dónde corre y quién lo usa">
            {kind === 'openrouter'
              ? 'Las conversaciones de los clientes habilitados salen a OpenRouter con la key de Atentina o la suya. El límite de gasto se pone en esa key, en OpenRouter: la plataforma no lo mide.'
              : 'Con un host interno, sus modelos son de todos los clientes. Con una URL pública, el servidor queda restringido: solo los clientes habilitados usan sus modelos.'}
          </Alert>
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancelar
            </Button>
            <Button type="submit" loading={busy} disabled={!valid}>
              {editing ? 'Guardar cambios' : 'Crear servidor'}
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}
