import {
  Alert,
  Anchor,
  Badge,
  Button,
  Card,
  Group,
  Modal,
  Paper,
  Stack,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { useState } from 'react';
import { Link } from 'react-router';
import { Dash } from '@/components/Badges';
import { confirmAction } from '@/components/confirm';
import { ModalSelect } from '@/components/ModalDropdown';
import { EmptyState, QueryState } from '@/components/QueryState';
import { errorMessage } from '@/api/errors';
import { formatDateTime } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  type KnowledgeBase,
  type KnowledgeGap,
  useAnswerKnowledgeGap,
  useDismissKnowledgeGap,
  useEntriesByBases,
  useKnowledgeBases,
  useKnowledgeGaps,
  useMergeKnowledgeGap,
  useUploadKnowledgeMedia,
} from './api';
import { PendingMediaEditor } from './KnowledgeMedia';
import {
  missingPendingDescriptions,
  type PendingMedia,
  revokePendingMedia,
  uploadPendingMedia,
} from './media';

type Dialog = { kind: 'answer' | 'merge'; gap: KnowledgeGap } | null;

const baseLabel = (b: KnowledgeBase) => `${b.name} (${b.slug})`;

/** Responder un hueco creando una entrada nueva (base, pregunta y respuesta editables). */
function AnswerGapModal({
  clientId,
  gap,
  bases,
  onClose,
}: {
  clientId: string;
  gap: KnowledgeGap;
  bases: KnowledgeBase[];
  onClose: () => void;
}) {
  const answer = useAnswerKnowledgeGap(clientId);
  const upload = useUploadKnowledgeMedia(clientId);
  const initialBase =
    gap.base && bases.some((b) => b.slug === gap.base) ? gap.base : (bases[0]?.slug ?? null);
  const [base, setBase] = useState<string | null>(initialBase);
  const [title, setTitle] = useState(gap.question);
  const [content, setContent] = useState(gap.team_answer ?? '');
  const [pending, setPending] = useState<PendingMedia[]>([]);
  const [showPendingErrors, setShowPendingErrors] = useState(false);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const busy = answer.isPending || uploading;

  const uploadTo = async (entryId: string, wasNew: boolean) => {
    setUploading(true);
    const result = await uploadPendingMedia({
      slug: base ?? '',
      entryId,
      items: pending,
      upload: (args) => upload.mutateAsync(args),
    });
    setUploading(false);
    if (result.uploaded.length) {
      const keys = new Set(result.uploaded.map((p) => p.key));
      setPending((current) => current.filter((p) => !keys.has(p.key)));
      result.uploaded.forEach(revokePendingMedia);
    }
    if (result.failed) {
      setMediaError(
        `La entrada ${wasNew ? 'se creó' : 'ya existe'}, pero no se pudo subir ${result.failed.file.name}: ${errorMessage(result.error)}`,
      );
      return false;
    }
    if (wasNew)
      notifySuccess(
        result.uploaded.length === 1
          ? 'Entrada agregada con 1 medio.'
          : result.uploaded.length > 1
            ? `Entrada agregada con ${result.uploaded.length} medios.`
            : 'Entrada agregada.',
      );
    else notifySuccess('Medios subidos.');
    return true;
  };

  const submit = async () => {
    if (!base) return;
    if (createdId) {
      if (pending.length && missingPendingDescriptions(pending)) {
        setShowPendingErrors(true);
        setMediaError('Completá la descripción de cada archivo.');
        return;
      }
      setShowPendingErrors(false);
      setMediaError(null);
      if (pending.length && (await uploadTo(createdId, false))) onClose();
      else if (!pending.length) onClose();
      return;
    }
    if (pending.length && missingPendingDescriptions(pending)) {
      setShowPendingErrors(true);
      setMediaError('Completá la descripción de cada archivo.');
      return;
    }
    setShowPendingErrors(false);
    setMediaError(null);
    let entryId: string | null;
    try {
      const res = await answer.mutateAsync({
        gapId: gap.id,
        body: { base, title: title.trim(), content },
      });
      entryId = res.entry_id;
    } catch (e) {
      notifyError(e, 'No se pudo agregar la entrada');
      return;
    }
    if (!entryId) {
      notifySuccess('Entrada agregada.');
      onClose();
      return;
    }
    setCreatedId(entryId);
    if (pending.length) {
      if (await uploadTo(entryId, true)) onClose();
      return;
    }
    notifySuccess('Entrada agregada.');
    onClose();
  };

  const locked = !!createdId;

  return (
    <Modal opened onClose={onClose} title="Responder y agregar" size="lg">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          La respuesta se guarda como una entrada de la base y los agentes la pueden usar.
        </Text>
        <ModalSelect
          label="Base"
          description="Dónde se guarda la entrada."
          data={bases.map((b) => ({ value: b.slug, label: baseLabel(b) }))}
          value={base}
          onChange={setBase}
          allowDeselect={false}
          disabled={locked || busy}
          withAsterisk
        />
        <TextInput
          label="Pregunta"
          value={title}
          onChange={(e) => setTitle(e.currentTarget.value)}
          maxLength={300}
          disabled={locked || busy}
          withAsterisk
        />
        <Textarea
          label="Respuesta"
          placeholder="Lo que tiene que contestar el agente."
          value={content}
          onChange={(e) => setContent(e.currentTarget.value)}
          maxLength={4000}
          disabled={locked || busy}
          autosize
          minRows={4}
          maxRows={10}
        />
        <Stack gap="xs">
          <div>
            <Text size="sm" fw={600}>
              Fotos y videos
            </Text>
            <Text size="xs" c="dimmed">
              Opcional: hasta 5, con descripción obligatoria. Se suben a la entrada nueva después de crearla.
            </Text>
          </div>
          {mediaError && (
            <Alert color={locked ? 'yellow' : 'red'} title="Fotos y videos">
              <Text size="sm">{mediaError}</Text>
            </Alert>
          )}
          <PendingMediaEditor
            items={pending}
            onChange={setPending}
            disabled={busy}
            showErrors={showPendingErrors}
            onLimitError={(message) => {
              if (message) setMediaError(message);
            }}
          />
        </Stack>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            {locked ? 'Cerrar' : 'Cancelar'}
          </Button>
          <Button
            disabled={!base || !title.trim()}
            loading={busy}
            onClick={() => void submit()}
          >
            {locked ? (pending.length ? 'Subir medios' : 'Cerrar') : 'Responder y agregar'}
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Fusionar un hueco con una entrada existente del cliente (contenido opcional para reemplazarlo). */
function MergeGapModal({
  clientId,
  gap,
  bases,
  onClose,
}: {
  clientId: string;
  gap: KnowledgeGap;
  bases: KnowledgeBase[];
  onClose: () => void;
}) {
  const merge = useMergeKnowledgeGap(clientId);
  const { entries, isPending, isError, refetch } = useEntriesByBases(
    clientId,
    bases.map((b) => b.slug),
  );
  const [entryId, setEntryId] = useState<string | null>(
    gap.answered_entry?.id ?? gap.similar_entry?.id ?? null,
  );
  const [content, setContent] = useState('');
  const selected = entries.find((e) => e.id === entryId);

  const submit = () => {
    if (!entryId) return;
    merge.mutate(
      {
        gapId: gap.id,
        body: { entry_id: entryId, ...(content.trim() ? { content } : {}) },
      },
      {
        onSuccess: () => {
          notifySuccess('Pregunta fusionada con la entrada.');
          onClose();
        },
        onError: (e) => notifyError(e, 'No se pudo fusionar'),
      },
    );
  };

  return (
    <Modal opened onClose={onClose} title="Fusionar con entrada" size="lg">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          La pregunta se suma a una entrada que ya existe: el agente va a encontrar esa respuesta.
        </Text>
        {isError && (
          <Alert color="red" title="No se pudieron cargar las entradas">
            <Button size="compact-sm" variant="subtle" color="red" onClick={refetch}>
              Reintentar
            </Button>
          </Alert>
        )}
        {!isError && entries.length === 0 && !isPending ? (
          <Text size="sm" c="dimmed">
            El cliente no tiene entradas todavía. Cerrá y usá «Responder y agregar».
          </Text>
        ) : (
          <ModalSelect
            label="Entrada"
            placeholder={isPending ? 'Cargando entradas…' : 'Elegí una entrada'}
            description={
              isPending
                ? 'Cargando las entradas de las bases…'
                : 'Se puede buscar por pregunta o por base.'
            }
            data={entries.map((e) => ({ value: e.id, label: `${e.base} · ${e.title}` }))}
            value={entryId}
            onChange={setEntryId}
            searchable
            allowDeselect={false}
            disabled={isPending}
            withAsterisk
          />
        )}
        {selected && (
          <Text size="xs" c="dimmed">
            Respuesta actual: {selected.content || 'sin texto'}
          </Text>
        )}
        <Textarea
          label="Respuesta (opcional)"
          description="Si la escribís, reemplaza la respuesta de la entrada elegida."
          value={content}
          onChange={(e) => setContent(e.currentTarget.value)}
          maxLength={4000}
          autosize
          minRows={3}
          maxRows={8}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancelar
          </Button>
          <Button
            disabled={!entryId}
            loading={merge.isPending}
            onClick={submit}
          >
            Fusionar
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Pestaña Pendientes: preguntas sin respuesta agrupadas, con sus conversaciones y acciones. */
export function GapsTab({ clientId, enabled = true }: { clientId: string; enabled?: boolean }) {
  const gaps = useKnowledgeGaps(clientId, 'pending', enabled);
  const bases = useKnowledgeBases(clientId);
  const dismiss = useDismissKnowledgeGap(clientId);
  const [dialog, setDialog] = useState<Dialog>(null);
  const baseList = bases.data ?? [];

  const discard = async (gap: KnowledgeGap) => {
    const ok = await confirmAction({
      title: '¿Descartar esta pregunta?',
      message: 'No se agrega a la base y una pregunta parecida no vuelve a aparecer en pendientes.',
      confirmLabel: 'Descartar',
      danger: true,
    });
    if (!ok) return;
    dismiss.mutate(gap.id, {
      onSuccess: () => notifySuccess('Pregunta descartada.'),
      onError: (e) => notifyError(e, 'No se pudo descartar'),
    });
  };

  return (
    <>
      <QueryState query={gaps}>
        {(page) =>
          page.items.length === 0 ? (
            <Card>
              <EmptyState>
                Todavía no hay preguntas sin respuesta. Cuando el agente no sepa algo y esté activado
                el registro de huecos, la pregunta aparece acá para que la respondas una vez y la use
                en todas las conversaciones.
              </EmptyState>
            </Card>
          ) : (
            <Stack gap="md">
              {page.items.map((gap) => (
                <Card key={gap.id}>
                  <Stack gap="sm">
                    <Group justify="space-between" align="flex-start" gap="sm" wrap="wrap">
                      <Stack gap={4} style={{ flex: 1, minWidth: 240 }}>
                        <Text fw={600} size="md">
                          {gap.question}
                        </Text>
                        <Group gap="xs" wrap="wrap" align="center">
                          <Badge color={gap.occurrences > 1 ? 'yellow' : 'gray'}>
                            {gap.occurrences === 1 ? '1 vez' : `${gap.occurrences} veces`}
                          </Badge>
                          <Text size="xs" c="dimmed">
                            Última vez: {formatDateTime(gap.last_seen_at)}
                          </Text>
                          <Text size="xs" c="dimmed">
                            Base sugerida: {gap.base ?? <Dash />}
                          </Text>
                        </Group>
                      </Stack>
                    </Group>
                    {gap.status === 'pending' && gap.answered_at && (
                      <Paper withBorder p="sm">
                        <Stack gap={4}>
                          <Group gap="xs" align="center" wrap="wrap">
                            <Badge color="orange">Volvió</Badge>
                            <Text size="sm" fw={600}>
                              Respondida el {formatDateTime(gap.answered_at)}
                              {gap.answered_entry
                                ? ` con «${gap.answered_entry.title}» (${gap.answered_entry.base})`
                                : ''}
                            </Text>
                          </Group>
                          <Text size="sm" c="dimmed">
                            Motivo probable:{' '}
                            {!gap.answered_entry
                              ? 'la entrada ya no existe'
                              : !gap.answered_entry.enabled
                                ? 'la entrada está desactivada'
                                : !gap.answered_entry.in_agent
                                  ? 'la base no está en el agente'
                                  : 'la búsqueda no la encontró: revisá la conversación'}
                            .
                          </Text>
                        </Stack>
                      </Paper>
                    )}
                    {gap.team_answer && (
                      <Paper withBorder p="sm">
                        <Text size="xs" c="dimmed" fw={600}>
                          Borrador del equipo
                        </Text>
                        <Text size="sm" style={{ whiteSpace: 'pre-line' }}>
                          {gap.team_answer}
                        </Text>
                      </Paper>
                    )}
                    {gap.similar_entry && (
                      <Text size="sm">
                        Entrada parecida:{' '}
                        <Anchor
                          component={Link}
                          to={`/knowledge?base=${encodeURIComponent(gap.similar_entry.base)}`}
                          inherit
                        >
                          {gap.similar_entry.title}
                        </Anchor>{' '}
                        <Text span size="xs" c="dimmed">
                          ({gap.similar_entry.base})
                        </Text>
                      </Text>
                    )}
                    {gap.conversations.length > 0 && (
                      <Stack gap={2}>
                        <Text size="xs" c="dimmed" fw={600}>
                          Conversaciones
                        </Text>
                        {gap.conversations.map((c) => (
                          <Anchor
                            key={c.conversation_id}
                            component={Link}
                            to={`/calls/${c.conversation_id}`}
                            size="sm"
                          >
                            {c.excerpt || 'Ver conversación'} · {formatDateTime(c.created_at)}
                          </Anchor>
                        ))}
                      </Stack>
                    )}
                    {gap.status === 'pending' && (
                      <Group gap="xs" justify="flex-end" wrap="wrap">
                        <Button
                          size="compact-sm"
                          onClick={() => setDialog({ kind: 'answer', gap })}
                        >
                          Responder y agregar
                        </Button>
                        <Button
                          size="compact-sm"
                          variant="default"
                          onClick={() => setDialog({ kind: 'merge', gap })}
                        >
                          Fusionar con entrada
                        </Button>
                        <Button
                          size="compact-sm"
                          variant="subtle"
                          color="red"
                          onClick={() => void discard(gap)}
                        >
                          Descartar
                        </Button>
                      </Group>
                    )}
                  </Stack>
                </Card>
              ))}
            </Stack>
          )
        }
      </QueryState>
      {dialog?.kind === 'answer' && (
        <AnswerGapModal
          clientId={clientId}
          gap={dialog.gap}
          bases={baseList}
          onClose={() => setDialog(null)}
        />
      )}
      {dialog?.kind === 'merge' && (
        <MergeGapModal
          clientId={clientId}
          gap={dialog.gap}
          bases={baseList}
          onClose={() => setDialog(null)}
        />
      )}
    </>
  );
}
