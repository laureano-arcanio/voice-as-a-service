import {
  ActionIcon,
  Alert,
  Button,
  FileButton,
  Group,
  Image,
  Paper,
  Stack,
  Text,
  TextInput,
  Tooltip,
} from '@mantine/core';
import {
  IconArrowDown,
  IconArrowUp,
  IconCheck,
  IconPhoto,
  IconTrash,
  IconUpload,
  IconVideo,
} from '@tabler/icons-react';
import { useEffect, useRef, useState } from 'react';
import { errorMessage } from '@/api/errors';
import { confirmAction } from '@/components/confirm';
import { ErrorAlert } from '@/components/QueryState';
import { formatBytes, formatMs } from '@/lib/format';
import { notifySuccess } from '@/lib/notify';
import {
  knowledgeMediaFileUrl,
  type KnowledgeMedia,
  useDeleteKnowledgeMedia,
  useKnowledgeMedia,
  useMoveKnowledgeMedia,
  useUpdateKnowledgeMedia,
} from './api';
import {
  createPendingMedia,
  MAX_MEDIA_DESCRIPTION,
  MAX_MEDIA_PER_ENTRY,
  type PendingMedia,
  revokePendingMedia,
} from './media';

/** Miniatura de un medio (imagen o video); si no hay archivo, el ícono del tipo. */
export function MediaThumb({
  tipo,
  src,
  alt,
  size = 56,
}: {
  tipo: string;
  src?: string | null;
  alt: string;
  size?: number;
}) {
  if (src && tipo === 'video') {
    return (
      <video
        src={src}
        aria-label={alt}
        muted
        playsInline
        preload="metadata"
        width={size}
        height={size}
        style={{
          objectFit: 'cover',
          borderRadius: 10,
          border: '1px solid var(--app-line)',
          background: 'var(--app-surface-2)',
          flex: 'none',
        }}
      />
    );
  }
  if (src) {
    return (
      <Image
        src={src}
        alt={alt}
        w={size}
        h={size}
        fit="cover"
        radius="md"
        style={{ border: '1px solid var(--app-line)', flex: 'none' }}
      />
    );
  }
  return (
    <Paper
      withBorder
      w={size}
      h={size}
      style={{
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        flex: 'none',
        background: 'var(--app-surface-2)',
      }}
    >
      {tipo === 'video' ? (
        <IconVideo size={20} color="var(--mantine-color-gray-6)" />
      ) : (
        <IconPhoto size={20} color="var(--mantine-color-gray-6)" />
      )}
    </Paper>
  );
}

function MediaDropzone({
  onFiles,
  disabled,
  remaining,
}: {
  onFiles: (files: File[]) => void;
  disabled?: boolean;
  remaining: number;
}) {
  const [over, setOver] = useState(false);
  return (
    <Paper
      withBorder
      p="sm"
      role="region"
      aria-label="Agregar fotos y videos"
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setOver(false);
        if (disabled) return;
        const files = Array.from(e.dataTransfer?.files ?? []);
        if (files.length) onFiles(files);
      }}
      style={{
        borderStyle: 'dashed',
        borderColor: over ? 'var(--mantine-color-blue-6)' : undefined,
        background: over ? 'var(--mantine-color-blue-0)' : undefined,
        opacity: disabled ? 0.6 : 1,
      }}
    >
      <Group justify="space-between" gap="sm" wrap="wrap">
        <Text size="xs" c="dimmed" style={{ flex: 1, minWidth: 200 }}>
          Arrastrá fotos o videos acá o elegilos. Hasta {MAX_MEDIA_PER_ENTRY} por entrada (
          {remaining > 0 ? `quedan ${remaining}` : 'sin lugar'}); fotos hasta 5 MB, videos MP4 H.264 hasta 16 MB.
        </Text>
        <FileButton
          multiple
          accept="image/*,video/*"
          disabled={disabled}
          onChange={(files) => files && onFiles(files)}
        >
          {(props) => (
            <Button {...props} variant="default" size="compact-sm" leftSection={<IconUpload size={14} />}>
              Elegir archivos
            </Button>
          )}
        </FileButton>
      </Group>
    </Paper>
  );
}

/** Fotos y videos pendientes (nueva entrada, responder un hueco o sumar a una entrada): miniatura,
 * descripción obligatoria, orden y quitar. Se suben al guardar. */
export function PendingMediaEditor({
  items,
  onChange,
  disabled = false,
  showErrors = false,
  existingCount = 0,
  onLimitError,
}: {
  items: PendingMedia[];
  onChange: (items: PendingMedia[]) => void;
  disabled?: boolean;
  showErrors?: boolean;
  existingCount?: number;
  onLimitError?: (message: string | null) => void;
}) {
  const remaining = Math.max(0, MAX_MEDIA_PER_ENTRY - existingCount - items.length);
  const itemsRef = useRef(items);
  useEffect(() => {
    itemsRef.current = items;
  }, [items]);
  useEffect(
    () => () => {
      itemsRef.current.forEach(revokePendingMedia);
    },
    [],
  );

  const add = (files: File[]) => {
    if (disabled || !files.length) return;
    if (remaining <= 0) {
      onLimitError?.(`Hasta ${MAX_MEDIA_PER_ENTRY} fotos y videos por entrada.`);
      return;
    }
    if (files.length > remaining)
      onLimitError?.(`Se agregaron ${remaining}: hasta ${MAX_MEDIA_PER_ENTRY} fotos y videos por entrada.`);
    else onLimitError?.(null);
    onChange([...items, ...createPendingMedia(files.slice(0, remaining))]);
  };

  const remove = (index: number) => {
    const item = items[index];
    if (!item) return;
    revokePendingMedia(item);
    onChange(items.filter((_, i) => i !== index));
  };

  const move = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= items.length) return;
    const next = [...items];
    [next[index], next[target]] = [next[target]!, next[index]!];
    onChange(next);
  };

  const setDescription = (index: number, description: string) =>
    onChange(items.map((it, i) => (i === index ? { ...it, description } : it)));

  return (
    <Stack gap="sm">
      <MediaDropzone onFiles={add} disabled={disabled} remaining={remaining} />
      {items.map((item, i) => (
        <Paper key={item.key} withBorder p="sm">
          <Group gap="sm" align="flex-start" wrap="nowrap">
            <MediaThumb
              tipo={item.file.type.startsWith('video/') ? 'video' : 'imagen'}
              src={item.preview}
              alt={`Vista previa de ${item.file.name}`}
            />
            <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
              <TextInput
                label="Descripción"
                placeholder="Qué muestra (ej. fachada del local)"
                aria-label={`Descripción de ${item.file.name}`}
                value={item.description}
                onChange={(e) => setDescription(i, e.currentTarget.value)}
                maxLength={MAX_MEDIA_DESCRIPTION}
                withAsterisk
                required
                disabled={disabled}
                error={
                  showErrors && !item.description.trim() ? 'La descripción es obligatoria.' : undefined
                }
              />
              <Text size="xs" c="dimmed" truncate>
                {item.file.name} · {formatBytes(item.file.size)}
              </Text>
            </Stack>
            <Group gap={4} wrap="nowrap">
              <Tooltip label="Subir" withArrow>
                <ActionIcon
                  variant="default"
                  size="sm"
                  aria-label={`Subir ${item.file.name}`}
                  disabled={disabled || i === 0}
                  onClick={() => move(i, -1)}
                >
                  <IconArrowUp size={14} />
                </ActionIcon>
              </Tooltip>
              <Tooltip label="Bajar" withArrow>
                <ActionIcon
                  variant="default"
                  size="sm"
                  aria-label={`Bajar ${item.file.name}`}
                  disabled={disabled || i === items.length - 1}
                  onClick={() => move(i, 1)}
                >
                  <IconArrowDown size={14} />
                </ActionIcon>
              </Tooltip>
              <Tooltip label="Quitar" withArrow>
                <ActionIcon
                  variant="subtle"
                  color="red"
                  size="sm"
                  aria-label={`Quitar ${item.file.name}`}
                  disabled={disabled}
                  onClick={() => remove(i)}
                >
                  <IconTrash size={14} />
                </ActionIcon>
              </Tooltip>
            </Group>
          </Group>
        </Paper>
      ))}
    </Stack>
  );
}

function ServerMediaRow({
  clientId,
  media,
  index,
  total,
  disabled,
  saving,
  moving,
  deleting,
  onSaveDescription,
  onMove,
  onDelete,
}: {
  clientId: string;
  media: KnowledgeMedia;
  index: number;
  total: number;
  disabled: boolean;
  saving: boolean;
  moving: boolean;
  deleting: boolean;
  onSaveDescription: (description: string) => void;
  onMove: (delta: number) => void;
  onDelete: () => void;
}) {
  const [description, setDescription] = useState(media.description);
  const previous = useRef(media.description);
  useEffect(() => {
    if (previous.current !== media.description) {
      previous.current = media.description;
      setDescription(media.description);
    }
  }, [media.description]);
  const trimmed = description.trim();
  const changed = trimmed !== media.description;
  const n = index + 1;

  return (
    <Paper withBorder p="sm">
      <Group gap="sm" align="flex-start" wrap="nowrap">
        <MediaThumb
          tipo={media.tipo}
          src={knowledgeMediaFileUrl(clientId, media.id)}
          alt={media.description}
        />
        <Stack gap={4} style={{ flex: 1, minWidth: 0 }}>
          <TextInput
            label="Descripción"
            aria-label={`Descripción del medio ${n}`}
            value={description}
            onChange={(e) => setDescription(e.currentTarget.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && changed && trimmed && !disabled && !saving) {
                onSaveDescription(trimmed);
              }
            }}
            maxLength={MAX_MEDIA_DESCRIPTION}
            withAsterisk
            disabled={disabled}
            error={!trimmed ? 'La descripción es obligatoria.' : undefined}
          />
          <Text size="xs" c="dimmed">
            {media.tipo} · {formatBytes(media.bytes)}
            {media.duration_ms != null ? ` · ${formatMs(media.duration_ms)}` : ''}
          </Text>
        </Stack>
        <Group gap={4} wrap="nowrap">
          <Tooltip label="Subir" withArrow>
            <ActionIcon
              variant="default"
              size="sm"
              aria-label={`Subir medio ${n}`}
              disabled={disabled || moving || index === 0}
              onClick={() => onMove(-1)}
            >
              <IconArrowUp size={14} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Bajar" withArrow>
            <ActionIcon
              variant="default"
              size="sm"
              aria-label={`Bajar medio ${n}`}
              disabled={disabled || moving || index === total - 1}
              onClick={() => onMove(1)}
            >
              <IconArrowDown size={14} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Guardar descripción" withArrow>
            <ActionIcon
              variant="default"
              size="sm"
              aria-label={`Guardar descripción del medio ${n}`}
              loading={saving}
              disabled={disabled || moving || deleting || !changed || !trimmed}
              onClick={() => onSaveDescription(trimmed)}
            >
              <IconCheck size={14} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label="Borrar" withArrow>
            <ActionIcon
              variant="subtle"
              color="red"
              size="sm"
              aria-label={`Borrar medio ${n}`}
              loading={deleting}
              disabled={disabled || moving || saving}
              onClick={onDelete}
            >
              <IconTrash size={14} />
            </ActionIcon>
          </Tooltip>
        </Group>
      </Group>
    </Paper>
  );
}

/** Fotos y videos ya guardados de una entrada: miniatura desde el archivo del panel, descripción
 * editable, orden y borrar. */
export function EntryMediaList({
  clientId,
  slug,
  entryId,
  disabled = false,
  onCount,
}: {
  clientId: string;
  slug: string;
  entryId: string;
  disabled?: boolean;
  onCount?: (count: number) => void;
}) {
  const query = useKnowledgeMedia(clientId, slug, entryId);
  const update = useUpdateKnowledgeMedia(clientId);
  const move = useMoveKnowledgeMedia(clientId);
  const remove = useDeleteKnowledgeMedia(clientId);
  const [error, setError] = useState<string | null>(null);
  const media = query.data ?? [];
  const count = media.length;

  useEffect(() => {
    onCount?.(count);
  }, [count, onCount]);

  if (query.isPending) {
    return (
      <Text size="xs" c="dimmed">
        Cargando fotos y videos…
      </Text>
    );
  }
  if (query.isError) {
    return <ErrorAlert error={query.error} onRetry={query.refetch} title="No se pudieron cargar los medios" />;
  }
  if (!media.length) {
    return (
      <Text size="xs" c="dimmed">
        Todavía no tiene fotos ni videos.
      </Text>
    );
  }

  const saveDescription = (m: KnowledgeMedia, description: string) => {
    setError(null);
    update.mutate(
      { mediaId: m.id, body: { description } },
      {
        onSuccess: () => notifySuccess('Descripción guardada.'),
        onError: (e) => setError(errorMessage(e)),
      },
    );
  };

  const reorder = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= media.length) return;
    const order = [...media];
    [order[index], order[target]] = [order[target]!, order[index]!];
    setError(null);
    move.mutate(order, { onError: (e) => setError(errorMessage(e)) });
  };

  const deleteMedia = async (m: KnowledgeMedia) => {
    const ok = await confirmAction({
      title: `¿Borrar este ${m.tipo === 'video' ? 'video' : 'foto'}?`,
      message: 'Deja de mostrarse con la respuesta y de buscarse. El archivo se borra si otra entrada no lo usa.',
      confirmLabel: 'Borrar',
      danger: true,
    });
    if (!ok) return;
    setError(null);
    remove.mutate(m.id, {
      onSuccess: () => notifySuccess('Medio borrado.'),
      onError: (e) => setError(errorMessage(e)),
    });
  };

  return (
    <Stack gap="xs">
      {error && (
        <Alert color="red" title="No se pudo actualizar el medio">
          <Text size="sm">{error}</Text>
        </Alert>
      )}
      <Stack gap="xs">
        {media.map((m, i) => (
          <ServerMediaRow
            key={m.id}
            clientId={clientId}
            media={m}
            index={i}
            total={media.length}
            disabled={disabled}
            saving={update.isPending && update.variables?.mediaId === m.id}
            moving={move.isPending}
            deleting={remove.isPending && remove.variables === m.id}
            onSaveDescription={(description) => saveDescription(m, description)}
            onMove={(delta) => reorder(i, delta)}
            onDelete={() => void deleteMedia(m)}
          />
        ))}
      </Stack>
    </Stack>
  );
}

