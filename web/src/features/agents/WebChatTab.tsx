import {
  Alert,
  Avatar,
  Badge,
  Button,
  Card,
  Code,
  ColorInput,
  CopyButton,
  FileButton,
  Group,
  Menu,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Switch,
  TagsInput,
  Text,
  Textarea,
  TextInput,
  Title,
} from '@mantine/core';
import { useForm } from '@mantine/form';
import {
  IconCheck,
  IconCopy,
  IconDots,
  IconExternalLink,
  IconInfoCircle,
  IconMessageChatbot,
  IconPhoto,
  IconPlayerPause,
  IconPlayerPlay,
  IconRefresh,
  IconTrash,
} from '@tabler/icons-react';
import { useState } from 'react';
import { ApiError } from '@/api/errors';
import type { Agent, WebChatUsage, WebWidget, WebWidgetState } from '@/api/types';
import { contrast, isHex, MIN_CONTRAST, WHITE } from '@/branding/color';
import { confirmAction } from '@/components/confirm';
import { CopyIcon } from '@/components/Copy';
import { PlanAlert } from '@/components/PlanGate';
import { QueryState } from '@/components/QueryState';
import { useMe } from '@/features/auth/api';
import { useFeatureLock } from '@/features/billing/features';
import { formatNumber } from '@/lib/format';
import { initials } from '@/lib/initials';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  normalizeOrigins,
  useCreateWebChat,
  useDeleteWebChat,
  useRemoveWebChatImage,
  useRotateWebChat,
  useSetWebChatImage,
  useUpdateWebChat,
  useWebChat,
} from './webChat';
import { type WebChatDraft, WebChatPreview } from './WebChatPreview';

const IMAGE_MAX_MB = 5;

type Values = {
  title: string;
  subtitle: string;
  color: string;
  position: string;
  welcome_text: string;
  privacy_url: string;
  hide_branding: boolean;
  allowed_origins: string[];
};

function toValues(widget: WebWidget): Values {
  return {
    title: widget.title,
    subtitle: widget.subtitle,
    color: widget.color,
    position: widget.position === 'left' ? 'left' : 'right',
    welcome_text: widget.welcome_text,
    privacy_url: widget.privacy_url,
    hide_branding: widget.hide_branding,
    allowed_origins: widget.allowed_origins,
  };
}

function ratio(value: number): string {
  return value.toFixed(2).replace('.', ',');
}

/** "312 de 300 conversaciones · 2.140 de 3.000 turnos este mes · 2 a la vez". */
function usageText(usage: WebChatUsage): string {
  const count = (
    item: WebChatUsage['conversations'],
    singular: string,
    plural: string,
    suffix = '',
  ) => {
    const word = item.used === 1 ? singular : plural;
    return item.limit == null
      ? `${formatNumber(item.used)} ${word}${suffix} (sin tope)`
      : `${formatNumber(item.used)} de ${formatNumber(item.limit)} ${word}${suffix}`;
  };
  return [
    count(usage.conversations, 'conversación', 'conversaciones'),
    count(usage.turns, 'turno', 'turnos', ' este mes'),
    usage.active.limit == null
      ? `${formatNumber(usage.active.used)} a la vez (sin tope)`
      : `${formatNumber(usage.active.used)} a la vez`,
  ].join(' · ');
}

/** "hace 2 h", "hace 5 min". */
function timeAgo(iso: string): string {
  const then = new Date(iso).getTime();
  if (Number.isNaN(then)) return 'hace un rato';
  const minutes = Math.max(0, Math.round((Date.now() - then) / 60_000));
  if (minutes < 1) return 'hace un momento';
  if (minutes < 60) return `hace ${minutes} min`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `hace ${hours} h`;
  return `hace ${Math.round(hours / 24)} d`;
}

function lastSeen(widget: WebWidget): string {
  if (!widget.last_seen_host) return 'Todavía no se usó';
  if (!widget.last_seen_at) return `Visto por última vez en ${widget.last_seen_host}`;
  return `Visto por última vez en ${widget.last_seen_host}, ${timeAgo(widget.last_seen_at)}`;
}

function originOf(url: string): string {
  try {
    return new URL(url, window.location.origin).origin;
  } catch {
    return '';
  }
}

/** Texto para el desarrollador: el snippet, dónde va y los dominios o CSP del chat. */
function instructions(widget: WebWidget, origins: string[]): string {
  const origin = originOf(widget.script_url) || originOf(widget.page_url);
  const domains = origins.length ? origins.join(', ') : 'todavía no cargaste ninguno';
  return [
    'Pegá este código antes de </body> en cada página donde quieras el chat:',
    '',
    widget.snippet,
    '',
    `Solo se muestra en estos dominios: ${domains}.`,
    '',
    'Si el sitio usa una política de seguridad (CSP), agregá el origen del chat:',
    `script-src ${origin}`,
    `frame-src ${origin}`,
  ].join('\n');
}

function Header({
  widget,
  state,
  onPause,
  onRotate,
  onDelete,
  pausing,
}: {
  widget: WebWidget;
  state: WebWidgetState;
  onPause: () => void;
  onRotate: () => void;
  onDelete: () => void;
  pausing: boolean;
}) {
  return (
    <Card>
      <Group justify="space-between" align="flex-start" mb="sm" wrap="nowrap">
        <div>
          <Group gap="xs">
            <Title order={4}>Chat web</Title>
            {widget.paused ? <Badge color="yellow">Pausado</Badge> : <Badge color="green">Activo</Badge>}
          </Group>
          <Text size="sm" c="dimmed">
            Los visitantes de tu sitio chatean por texto con este agente. Las conversaciones usan los límites
            del chat web del plan.
          </Text>
        </div>
        <Group gap="xs" wrap="nowrap">
          <Button
            variant="default"
            leftSection={widget.paused ? <IconPlayerPlay size={16} /> : <IconPlayerPause size={16} />}
            onClick={onPause}
            loading={pausing}
          >
            {widget.paused ? 'Reanudar' : 'Pausar'}
          </Button>
          <Menu position="bottom-end" withinPortal>
            <Menu.Target>
              <Button variant="default" px="xs" aria-label="Más acciones del chat web">
                <IconDots size={18} />
              </Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Item leftSection={<IconRefresh size={16} />} onClick={onRotate}>
                Regenerar código
              </Menu.Item>
              <Menu.Item color="red" leftSection={<IconTrash size={16} />} onClick={onDelete}>
                Borrar
              </Menu.Item>
            </Menu.Dropdown>
          </Menu>
        </Group>
      </Group>
      <Stack gap={4}>
        <Text size="sm">{usageText(state.usage)}</Text>
        <Text size="xs" c="dimmed">
          {lastSeen(widget)}
        </Text>
        {!state.enabled && (
          <Alert color="yellow" icon={<IconInfoCircle size={18} />} mt="xs">
            La página pública todavía no está habilitada en el servidor: el chat muestra "no disponible".
          </Alert>
        )}
      </Stack>
    </Card>
  );
}

function DomainsCard({
  widget,
  origins,
  onChange,
  error,
}: {
  widget: WebWidget;
  origins: string[];
  onChange: (origins: string[]) => void;
  error?: string;
}) {
  return (
    <Card>
      <Stack gap="sm">
        <Title order={5}>Dónde aparece</Title>
        <TagsInput
          label="Dominios permitidos"
          description="Solo el dominio de tu sitio, sin https ni ruta: misitio.com.ar, o *.misitio.com.ar con los subdominios. No van dominios públicos como com.ar o github.io. localhost:3000 para probar en tu máquina."
          placeholder="mitienda.com.ar"
          maxTags={20}
          value={origins}
          onChange={onChange}
          error={error}
          clearable
        />
        {origins.length === 0 && (
          <Alert color="yellow" icon={<IconInfoCircle size={18} />}>
            No se muestra en ningún sitio: agregá al menos un dominio.
          </Alert>
        )}
        <Stack gap={4}>
          <Text size="sm" fw={600}>
            Código para pegar
          </Text>
          <Group gap="xs" align="flex-start" wrap="nowrap">
            <Code block style={{ flex: 1, whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              {widget.snippet}
            </Code>
            <CopyIcon value={widget.snippet} label="Copiar código" />
          </Group>
        </Stack>
        <Group gap="sm" wrap="wrap" align="center">
          <Button
            component="a"
            href={widget.test_url}
            target="_blank"
            rel="noopener"
            variant="default"
            leftSection={<IconExternalLink size={16} />}
          >
            Probar en una página de prueba
          </Button>
          <Text size="xs" c="dimmed">
            Abre una página con el chat: cuenta como uso real.
          </Text>
        </Group>
        <Group gap="sm" wrap="wrap" align="center">
          <CopyButton value={instructions(widget, origins)} timeout={2000}>
            {({ copied, copy }) => (
              <Button
                variant="default"
                leftSection={copied ? <IconCheck size={16} /> : <IconCopy size={16} />}
                onClick={copy}
              >
                {copied ? 'Copiado' : 'Copiar instrucciones para mi desarrollador'}
              </Button>
            )}
          </CopyButton>
          <Text size="xs" c="dimmed">
            Incluye el código, dónde va y lo que hace falta para sitios con CSP.
          </Text>
        </Group>
      </Stack>
    </Card>
  );
}

function WidgetEditor({
  agent,
  state,
  widget,
}: {
  agent: Agent;
  state: WebWidgetState;
  widget: WebWidget;
}) {
  const update = useUpdateWebChat(agent.id);
  const rotate = useRotateWebChat(agent.id);
  const del = useDeleteWebChat(agent.id);
  const setImage = useSetWebChatImage(agent.id);
  const removeImage = useRemoveWebChatImage(agent.id);
  // La marca blanca del plan habilita "Ocultar con Atentina".
  const whiteLabel = !useFeatureLock('white_label').locked;
  const form = useForm<Values>({ initialValues: toValues(widget) });
  const v = form.values;
  const colorRatio = isHex(v.color) ? contrast(WHITE, v.color) : 0;
  const [localOriginErrors, setLocalOriginErrors] = useState<string[]>([]);

  const serverErrors = update.error instanceof ApiError ? update.error.errors : [];
  const errorFor = (path: string) => serverErrors.find((e) => e.path === path)?.message;
  const originServerErrors = serverErrors
    .filter((e) => e.path.startsWith('allowed_origins'))
    .map((e) => {
      const i = Number(e.path.split('.')[1]);
      return Number.isFinite(i) ? `Dominio ${i + 1}: ${e.message}` : e.message;
    });
  const domainErrors = [...localOriginErrors, ...originServerErrors];

  const save = form.onSubmit((values) => {
    const { origins, errors } = normalizeOrigins(values.allowed_origins);
    setLocalOriginErrors(errors);
    if (errors.length) return;
    update.mutate(
      {
        title: values.title.trim(),
        subtitle: values.subtitle.trim(),
        color: values.color,
        position: values.position,
        welcome_text: values.welcome_text.trim(),
        privacy_url: values.privacy_url.trim(),
        hide_branding: values.hide_branding,
        allowed_origins: origins,
      },
      {
        onSuccess: (saved) => {
          const next = toValues(saved);
          form.setInitialValues(next);
          form.setValues(next);
          form.resetDirty();
          notifySuccess('Chat web guardado.');
        },
        onError: (e) => notifyError(e),
      },
    );
  });

  const togglePause = () =>
    update.mutate(
      { paused: !widget.paused },
      {
        onSuccess: () =>
          notifySuccess(
            widget.paused
              ? 'El chat vuelve a mostrarse.'
              : 'Chat web pausado. Las conversaciones en curso se cerraron.',
          ),
        onError: (e) => notifyError(e),
      },
    );

  const regenerate = async () => {
    const ok = await confirmAction({
      title: 'Regenerar código',
      message:
        'Se crea un código nuevo con la misma configuración. El que está pegado en el sitio deja de mostrar el chat enseguida. Las conversaciones en curso se cierran.',
      confirmLabel: 'Regenerar',
    });
    if (ok)
      rotate.mutate(undefined, {
        onSuccess: () => notifySuccess('Código nuevo creado. Pegá el nuevo snippet.'),
        onError: (e) => notifyError(e),
      });
  };

  const remove = async () => {
    const ok = await confirmAction({
      title: 'Borrar chat web',
      message:
        'El chat deja de mostrarse en el sitio. Las conversaciones en curso se cierran; las que entraron se conservan.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (ok)
      del.mutate(undefined, {
        onSuccess: () => notifySuccess('Chat web borrado.'),
        onError: (e) => notifyError(e),
      });
  };

  const uploadImage = (file: File | null) => {
    if (!file) return;
    if (file.size > IMAGE_MAX_MB * 1024 * 1024) {
      notifyError(new Error(`La imagen pasa de ${IMAGE_MAX_MB} MB.`));
      return;
    }
    setImage.mutate(file, {
      onSuccess: () => notifySuccess('Imagen actualizada.'),
      onError: (e) => notifyError(e),
    });
  };

  const draft: WebChatDraft = {
    title: v.title.trim() || state.default_title,
    subtitle: v.subtitle.trim(),
    image_url: widget.image_url,
    color: v.color,
    position: v.position === 'left' ? 'left' : 'right',
    welcome_text: v.welcome_text.trim(),
    privacy_url: v.privacy_url.trim(),
    hide_branding: v.hide_branding && whiteLabel,
  };

  return (
    <Stack gap="md">
      <Header
        widget={widget}
        state={state}
        onPause={togglePause}
        onRotate={() => void regenerate()}
        onDelete={() => void remove()}
        pausing={update.isPending && !form.isDirty()}
      />
      <form onSubmit={save}>
        <Stack gap="md">
          <DomainsCard
            widget={widget}
            origins={v.allowed_origins}
            onChange={(origins) => {
              setLocalOriginErrors(normalizeOrigins(origins).errors);
              update.reset();
              form.setFieldValue('allowed_origins', origins);
            }}
            error={domainErrors.length ? domainErrors.join(' ') : undefined}
          />
          <SimpleGrid cols={{ base: 1, lg: 2 }} spacing="md">
            <Card>
              <Stack gap="sm">
                <Title order={5}>Apariencia</Title>
                <Group gap="sm" wrap="nowrap">
                  <Avatar
                    size={56}
                    radius={999}
                    color="blue"
                    variant="light"
                    fw={800}
                    src={widget.image_url}
                    bg={widget.image_url ? 'white' : undefined}
                  >
                    {initials(v.title.trim() || state.default_title)}
                  </Avatar>
                  <Stack gap={4}>
                    <Group gap="xs">
                      <FileButton onChange={uploadImage} accept="image/png,image/jpeg,image/webp">
                        {(props) => (
                          <Button
                            {...props}
                            variant="default"
                            size="xs"
                            leftSection={<IconPhoto size={14} />}
                            loading={setImage.isPending}
                          >
                            {widget.image_url ? 'Cambiar imagen' : 'Subir imagen'}
                          </Button>
                        )}
                      </FileButton>
                      {widget.image_url && (
                        <Button
                          variant="subtle"
                          color="gray"
                          size="xs"
                          loading={removeImage.isPending}
                          onClick={() =>
                            removeImage.mutate(undefined, {
                              onSuccess: () => notifySuccess('Volvió la inicial del agente.'),
                              onError: (e) => notifyError(e),
                            })
                          }
                        >
                          Quitar
                        </Button>
                      )}
                    </Group>
                    <Text size="xs" c="dimmed">
                      Logo o foto, PNG, JPG o WebP hasta {IMAGE_MAX_MB} MB. Se recorta en círculo. Sin imagen:
                      las iniciales.
                    </Text>
                  </Stack>
                </Group>
                <TextInput
                  label="Título"
                  placeholder={state.default_title}
                  description="Vacío: el nombre del agente"
                  maxLength={64}
                  {...form.getInputProps('title')}
                />
                <TextInput
                  label="Subtítulo"
                  placeholder="Respondemos tus consultas"
                  maxLength={120}
                  {...form.getInputProps('subtitle')}
                />
                <ColorInput
                  label="Color"
                  description="El de la burbuja y los botones del chat."
                  format="hex"
                  withEyeDropper={false}
                  error={errorFor('color')}
                  {...form.getInputProps('color')}
                />
                {isHex(v.color) ? (
                  <Text size="xs" c="dimmed" mt={-8}>
                    {colorRatio >= MIN_CONTRAST
                      ? `Texto blanco sobre el color (${ratio(colorRatio)}:1).`
                      : `Texto oscuro sobre el color (${ratio(colorRatio)}:1 con blanco).`}
                  </Text>
                ) : (
                  <Text size="xs" c="dimmed" mt={-8}>
                    Sin color: usa el azul del panel.
                  </Text>
                )}
                <Stack gap={4}>
                  <Text size="sm" fw={600}>
                    Posición
                  </Text>
                  <SegmentedControl
                    data={[
                      { value: 'right', label: 'Derecha' },
                      { value: 'left', label: 'Izquierda' },
                    ]}
                    value={v.position}
                    onChange={(value) => form.setFieldValue('position', value)}
                  />
                </Stack>
                <Textarea
                  label="Bienvenida"
                  description="Primer mensaje que ve el visitante. Sin variables {{...}}."
                  placeholder="¡Hola! ¿En qué te puedo ayudar?"
                  maxLength={500}
                  autosize
                  minRows={2}
                  error={errorFor('welcome_text')}
                  {...form.getInputProps('welcome_text')}
                />
                <TextInput
                  label="Privacidad"
                  placeholder="https://mitienda.com.ar/privacidad"
                  description="Link al pie del chat. Vacío: no se muestra."
                  maxLength={500}
                  error={errorFor('privacy_url')}
                  {...form.getInputProps('privacy_url')}
                />
                <Switch
                  label="Ocultar con Atentina"
                  description={
                    whiteLabel
                      ? 'Sin el pie "con Atentina".'
                      : 'Tu plan no incluye la marca blanca: el pie sigue visible.'
                  }
                  disabled={!whiteLabel}
                  checked={v.hide_branding}
                  onChange={(e) => form.setFieldValue('hide_branding', e.currentTarget.checked)}
                />
                <Group justify="flex-end">
                  <Button type="submit" disabled={!form.isDirty()} loading={update.isPending}>
                    Guardar
                  </Button>
                </Group>
              </Stack>
            </Card>
            <Card>
              <Stack gap="sm">
                <Group justify="space-between" align="center">
                  <Title order={5}>Vista previa</Title>
                  <Text size="xs" c="dimmed">
                    Se actualiza con los cambios, sin guardar.
                  </Text>
                </Group>
                <WebChatPreview pageUrl={widget.page_url} draft={draft} />
              </Stack>
            </Card>
          </SimpleGrid>
        </Stack>
      </form>
    </Stack>
  );
}

function NoWebChat({ agent, state }: { agent: Agent; state: WebWidgetState }) {
  const create = useCreateWebChat(agent.id);
  // Los avisos técnicos son del admin que entró como el cliente.
  const support = !!useMe().data?.support;
  const { plan_max: max, plan_used: used } = state;
  const blocked = agent.archived
    ? 'El agente está archivado.'
    : max === 0
      ? 'Tu plan no incluye el chat web.'
      : max != null && used >= max
        ? `Usaste ${max === 1 ? 'el chat web' : `los ${max} chats web`} de tu plan.`
        : null;
  return (
    <Stack gap="md">
      <PlanAlert feature="web_chat" what="el chat web" />
      <Card>
        <Stack gap="sm" align="flex-start">
          <Group gap="xs">
            <IconMessageChatbot size={20} />
            <Title order={4}>Chat web</Title>
          </Group>
          <Text size="sm" c="dimmed" maw={640}>
            Pegá una burbuja en tu sitio para que los visitantes chateen con este agente por texto, sin número
            de teléfono. Sirve para una web, una landing o un centro de ayuda. Las conversaciones usan el chat
            web del plan.
          </Text>
          {blocked && (
            <Text size="sm" c="yellow.7">
              {blocked}
              {support && max != null && !agent.archived && ' Se cambia en el tier o con un ajuste del cliente.'}
            </Text>
          )}
          <Button
            leftSection={<IconMessageChatbot size={16} />}
            disabled={!!blocked}
            loading={create.isPending}
            onClick={() =>
              create.mutate(
                {},
                { onSuccess: () => notifySuccess('Chat web creado.'), onError: (e) => notifyError(e) },
              )
            }
          >
            Crear chat web
          </Button>
          {!state.enabled && support && (
            <Text size="xs" c="dimmed">
              Falta habilitar la página pública en el servidor: TURNSTILE_SITE_KEY y TURNSTILE_SECRET_KEY.
            </Text>
          )}
        </Stack>
      </Card>
    </Stack>
  );
}

export function WebChatTab({ agent }: { agent: Agent }) {
  const query = useWebChat(agent.id);
  return (
    <QueryState query={query}>
      {(state) =>
        state.widget ? (
          <WidgetEditor key={state.widget.id} agent={agent} state={state} widget={state.widget} />
        ) : (
          <NoWebChat agent={agent} state={state} />
        )
      }
    </QueryState>
  );
}
