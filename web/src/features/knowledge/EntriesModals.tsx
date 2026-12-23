import {
  Alert,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  Stack,
  Table,
  Text,
  Textarea,
  TextInput,
  Tooltip,
} from '@mantine/core';
import { IconSearch } from '@tabler/icons-react';
import { useState } from 'react';
import { Dash } from '@/components/Badges';
import { ModalMultiSelect } from '@/components/ModalDropdown';
import { errorMessage } from '@/api/errors';
import { CsvFileInput } from '@/features/contacts/ContactModals';
import { formatNumber, slugify } from '@/lib/format';
import { notifyError, notifySuccess } from '@/lib/notify';
import {
  type KnowledgeBase,
  type KnowledgeEntry,
  type KnowledgeImportOut,
  type KnowledgeSearchIn,
  knowledgeMediaFileUrl,
  useCreateKnowledgeBase,
  useCreateKnowledgeEntry,
  useImportKnowledgeEntries,
  useSearchKnowledge,
  useUpdateKnowledgeEntry,
  useUploadKnowledgeMedia,
} from './api';
import { EntryMediaList, MediaThumb, PendingMediaEditor } from './KnowledgeMedia';
import {
  MAX_MEDIA_PER_ENTRY,
  missingPendingDescriptions,
  type PendingMedia,
  revokePendingMedia,
  uploadPendingMedia,
} from './media';

const SLUG_RE = /^[a-z][a-z0-9_]{1,63}$/;
const MAX_SLUG = 64;
const MAX_TITLE = 300;
const MAX_CONTENT = 4000;

/** Identificador de una base a partir del nombre: cumple SLUG_RE y evita colisiones con los slugs del cliente. */
function baseSlug(name: string, existing: string[] = []): string {
  const raw = slugify(name).replace(/_+$/, '');
  let base = raw || 'base';
  if (/^[0-9]/.test(base)) base = `b_${base}`;
  if (base.length > MAX_SLUG) base = base.slice(0, MAX_SLUG).replace(/_+$/, '');
  if (base.length < 2) base = `${base}_`;
  const taken = new Set(existing);
  if (!taken.has(base)) return base;
  for (let n = 2; ; n += 1) {
    const suffix = `_${n}`;
    const head = base.slice(0, MAX_SLUG - suffix.length).replace(/_+$/, '') || 'base';
    const candidate = `${head}${suffix}`;
    if (!taken.has(candidate)) return candidate;
  }
}

/** Alta de una base de conocimiento (solo Admin del cliente). */
export function BaseModal({
  clientId,
  existingSlugs = [],
  onClose,
  onCreated,
}: {
  clientId: string;
  existingSlugs?: string[];
  onClose: () => void;
  onCreated: (slug: string) => void;
}) {
  const create = useCreateKnowledgeBase(clientId);
  const [slug, setSlug] = useState('');
  const [slugEdited, setSlugEdited] = useState(false);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const effectiveSlug = slugEdited ? slug : name.trim() ? baseSlug(name, existingSlugs) : '';
  const slugError =
    effectiveSlug && !SLUG_RE.test(effectiveSlug)
      ? 'Minúsculas, números y _, empezando con letra: de 2 a 64 caracteres (ej. precios).'
      : undefined;

  const submit = () => {
    if (!name.trim() || !effectiveSlug || slugError) return;
    create.mutate(
      { slug: effectiveSlug, name: name.trim(), description: description.trim() },
      {
        onSuccess: (base) => {
          notifySuccess('Base creada.');
          onCreated(base.slug);
          onClose();
        },
        onError: (e) => notifyError(e, 'No se pudo crear la base'),
      },
    );
  };

  return (
    <Modal opened onClose={onClose} title="Nueva base" size="md">
      <Stack gap="sm">
        <TextInput
          label="Nombre"
          placeholder="Preguntas frecuentes"
          value={name}
          onChange={(e) => setName(e.currentTarget.value)}
          maxLength={100}
          withAsterisk
          data-autofocus
        />
        <TextInput
          label="Identificador"
          description="Se genera desde el nombre; podés cambiarlo. No se cambia después."
          placeholder="preguntas_frecuentes"
          value={effectiveSlug}
          onChange={(e) => {
            setSlug(e.currentTarget.value);
            setSlugEdited(true);
          }}
          error={slugError}
          maxLength={MAX_SLUG}
          withAsterisk
        />
        <Textarea
          label="Descripción"
          description="Qué hay en la base: la lee el agente para elegirla."
          placeholder="Lista de precios y formas de pago"
          value={description}
          onChange={(e) => setDescription(e.currentTarget.value)}
          maxLength={500}
          autosize
          minRows={2}
          maxRows={5}
        />
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancelar
          </Button>
          <Button
            disabled={!effectiveSlug || !name.trim() || !!slugError}
            loading={create.isPending}
            onClick={submit}
          >
            Crear base
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Alta y edición de una entrada (pregunta, respuesta y fotos o videos). */
export function EntryModal({
  clientId,
  slug,
  entry,
  onClose,
}: {
  clientId: string;
  slug: string;
  entry: KnowledgeEntry | null;
  onClose: () => void;
}) {
  const create = useCreateKnowledgeEntry(clientId, slug);
  const update = useUpdateKnowledgeEntry(clientId, slug);
  const upload = useUploadKnowledgeMedia(clientId);
  const [title, setTitle] = useState(entry?.title ?? '');
  const [content, setContent] = useState(entry?.content ?? '');
  const [pending, setPending] = useState<PendingMedia[]>([]);
  const [showPendingErrors, setShowPendingErrors] = useState(false);
  const [mediaError, setMediaError] = useState<string | null>(null);
  const [mediaCount, setMediaCount] = useState(0);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const activeId = entry?.id ?? createdId;
  const busy = create.isPending || update.isPending || uploading;

  const submit = async () => {
    if (!title.trim()) return;
    if (pending.length && missingPendingDescriptions(pending)) {
      setShowPendingErrors(true);
      setMediaError('Completá la descripción de cada archivo.');
      return;
    }
    setShowPendingErrors(false);
    setMediaError(null);
    const body = { title: title.trim(), content };
    let entryId = activeId;
    const wasNew = !entryId;
    try {
      if (entryId) {
        await update.mutateAsync({ entryId, body });
      } else {
        const created = await create.mutateAsync(body);
        entryId = created.id;
        setCreatedId(created.id);
      }
    } catch (e) {
      notifyError(e, wasNew ? 'No se pudo crear la entrada' : 'No se pudo guardar la entrada');
      return;
    }
    if (!entryId) return;
    let uploadedCount = 0;
    if (pending.length) {
      setUploading(true);
      const result = await uploadPendingMedia({
        slug,
        entryId,
        items: pending,
        upload: (args) => upload.mutateAsync(args),
      });
      setUploading(false);
      uploadedCount = result.uploaded.length;
      if (result.uploaded.length) {
        const keys = new Set(result.uploaded.map((p) => p.key));
        setPending((current) => current.filter((p) => !keys.has(p.key)));
        result.uploaded.forEach(revokePendingMedia);
      }
      if (result.failed) {
        setMediaError(
          `La entrada ${wasNew ? 'se creó' : 'se guardó'}, pero no se pudo subir ${result.failed.file.name}: ${errorMessage(result.error)}`,
        );
        return;
      }
    }
    const withMedia =
      uploadedCount === 1 ? ' con 1 medio' : uploadedCount > 1 ? ` con ${uploadedCount} medios` : '';
    notifySuccess(wasNew ? `Entrada creada${withMedia}.` : `Entrada guardada${withMedia}.`);
    onClose();
  };

  return (
    <Modal opened onClose={onClose} title={activeId ? 'Editar entrada' : 'Nueva entrada'} size="lg">
      <Stack gap="sm">
        <TextInput
          label="Pregunta"
          description="Lo que la persona podría preguntar, con sus palabras."
          placeholder="¿Cuál es el horario de atención?"
          value={title}
          onChange={(e) => setTitle(e.currentTarget.value)}
          maxLength={MAX_TITLE}
          withAsterisk
          data-autofocus
        />
        <Textarea
          label="Respuesta"
          description={`Lo que contesta el agente. Hasta ${formatNumber(MAX_CONTENT, 0)} caracteres.`}
          placeholder="Atendemos de lunes a viernes de 9 a 18."
          value={content}
          onChange={(e) => setContent(e.currentTarget.value)}
          maxLength={MAX_CONTENT}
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
              Hasta {MAX_MEDIA_PER_ENTRY} por entrada. Se mandan con la respuesta en WhatsApp y chat web; la
              descripción es lo que busca el agente. Se guardan al guardar la entrada.
            </Text>
          </div>
          {mediaError && (
            <Alert color="red" title="Fotos y videos">
              <Text size="sm">{mediaError}</Text>
            </Alert>
          )}
          {activeId && (
            <EntryMediaList
              clientId={clientId}
              slug={slug}
              entryId={activeId}
              disabled={busy}
              onCount={setMediaCount}
            />
          )}
          <PendingMediaEditor
            items={pending}
            onChange={setPending}
            disabled={busy}
            showErrors={showPendingErrors}
            existingCount={activeId ? mediaCount : 0}
            onLimitError={(message) => {
              if (message) setMediaError(message);
            }}
          />
        </Stack>
        <Group justify="flex-end">
          <Button variant="default" onClick={onClose}>
            Cancelar
          </Button>
          <Button disabled={!title.trim()} loading={busy} onClick={() => void submit()}>
            Guardar
          </Button>
        </Group>
      </Stack>
    </Modal>
  );
}

/** Importa un CSV de entradas y muestra el resultado con los errores por fila. */
export function ImportModal({
  clientId,
  slug,
  onClose,
}: {
  clientId: string;
  slug: string;
  onClose: () => void;
}) {
  const imp = useImportKnowledgeEntries(clientId, slug);
  const [csv, setCsv] = useState('');
  const [result, setResult] = useState<KnowledgeImportOut | null>(null);

  return (
    <Modal opened onClose={onClose} title={`Importar entradas en ${slug}`} size="lg">
      {result ? (
        <Stack gap="sm">
          <Alert color={result.created > 0 ? 'green' : 'yellow'}>
            {result.created === 0
              ? 'No se importó ninguna entrada.'
              : result.created === 1
                ? 'Se importó 1 entrada.'
                : `Se importaron ${result.created} entradas.`}
          </Alert>
          {result.errors.length > 0 && (
            <Stack gap="xs">
              <Text size="sm" fw={600}>
                Filas que no entraron
              </Text>
              <Table.ScrollContainer minWidth={420} mah={260}>
                <Table>
                  <Table.Thead>
                    <Table.Tr>
                      <Table.Th>Fila</Table.Th>
                      <Table.Th>Motivo</Table.Th>
                    </Table.Tr>
                  </Table.Thead>
                  <Table.Tbody>
                    {result.errors.map((e, i) => (
                      <Table.Tr key={i}>
                        <Table.Td className="mono">{e.row}</Table.Td>
                        <Table.Td>{e.message}</Table.Td>
                      </Table.Tr>
                    ))}
                  </Table.Tbody>
                </Table>
              </Table.ScrollContainer>
            </Stack>
          )}
          <Group justify="flex-end">
            <Button onClick={onClose}>Listo</Button>
          </Group>
        </Stack>
      ) : (
        <Stack gap="sm">
          <Textarea
            label="Entradas (CSV)"
            description="Una fila por entrada: pregunta,respuesta (o base,pregunta,respuesta para elegir la base en cada fila). Encabezado opcional; coma o punto y coma."
            placeholder={'pregunta,respuesta\n¿Cuál es el horario?,De lunes a viernes de 9 a 18'}
            autosize
            minRows={5}
            maxRows={12}
            classNames={{ input: 'mono' }}
            value={csv}
            onChange={(e) => setCsv(e.currentTarget.value)}
            data-autofocus
          />
          <CsvFileInput onText={setCsv} />
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancelar
            </Button>
            <Button
              disabled={!csv.trim()}
              loading={imp.isPending}
              onClick={() =>
                imp.mutate(
                  { csv },
                  {
                    onSuccess: (r) => {
                      setResult(r);
                      if (r.created > 0)
                        notifySuccess(
                          r.created === 1 ? '1 entrada importada.' : `${r.created} entradas importadas.`,
                        );
                    },
                    onError: (e) => notifyError(e, 'No se pudo importar'),
                  },
                )
              }
            >
              Importar
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  );
}

/** Prueba la misma búsqueda que usa el agente, con puntajes y el motivo si no se pudo buscar. */
export function SearchModal({
  clientId,
  bases,
  onClose,
}: {
  clientId: string;
  bases: KnowledgeBase[];
  onClose: () => void;
}) {
  const search = useSearchKnowledge(clientId);
  const [query, setQuery] = useState('');
  const [selected, setSelected] = useState<string[]>([]);
  const [maxResults, setMaxResults] = useState(3);

  const submit = () => {
    if (!query.trim()) return;
    const body: KnowledgeSearchIn = {
      query: query.trim(),
      max_results: maxResults,
      channel: 'webchat',
      ...(selected.length ? { bases: selected } : {}),
    };
    search.mutate(body);
  };
  const out = search.data;

  return (
    <Modal opened onClose={onClose} title="Probar búsqueda" size="xl">
      <Stack gap="sm">
        <Text size="sm" c="dimmed">
          Buscá como lo haría tu agente: combina coincidencia de palabras con significado.
        </Text>
        <TextInput
          label="Consulta"
          placeholder="¿Cuál es el horario de atención?"
          value={query}
          onChange={(e) => setQuery(e.currentTarget.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') submit();
          }}
          maxLength={500}
          data-autofocus
        />
        <Group align="flex-end" gap="sm" wrap="wrap">
          <ModalMultiSelect
            label="Bases"
            description="Vacío: todas las del cliente."
            data={bases.map((b) => ({ value: b.slug, label: `${b.name} (${b.slug})` }))}
            value={selected}
            onChange={setSelected}
            clearable
            searchable
            w={320}
          />
          <NumberInput
            label="Resultados"
            value={maxResults}
            onChange={(v) =>
              setMaxResults(typeof v === 'number' ? Math.min(10, Math.max(1, Math.round(v))) : 3)
            }
            min={1}
            max={10}
            allowDecimal={false}
            w={120}
          />
          <Button
            leftSection={<IconSearch size={16} />}
            loading={search.isPending}
            disabled={!query.trim()}
            onClick={submit}
          >
            Buscar
          </Button>
        </Group>
        {search.isError && (
          <Alert color="red" title="No se pudo buscar">
            <Text size="sm">{errorMessage(search.error)}</Text>
          </Alert>
        )}
        {out && !out.ok && (
          <Alert color="red" title={`No se pudo buscar${out.reason ? `: ${out.reason}` : ''}`} />
        )}
        {out && out.ok && (
          <Stack gap="sm">
            {out.results.length === 0 ? (
              <Text size="sm" c="dimmed" ta="center" py="md">
                No hay resultados para esa consulta.
              </Text>
            ) : (
              <Stack gap="xs">
                {out.results.map((r) => (
                  <Paper key={r.entry_id} withBorder p="sm">
                    <Group justify="space-between" gap="sm" wrap="nowrap" align="flex-start">
                      <Stack gap={2} style={{ minWidth: 0 }}>
                        <Text size="sm" fw={600}>
                          {r.title}
                        </Text>
                        <Text size="xs" c="dimmed">
                          Base: {r.base}
                        </Text>
                        {r.content && (
                          <Text size="sm" lineClamp={3}>
                            {r.content}
                          </Text>
                        )}
                        {r.media && r.media.length > 0 && (
                          <Group gap="xs" mt={6} align="flex-start">
                            {r.media.map((m) => (
                              <Stack key={m.id} gap={2} align="center" maw={88}>
                                <Tooltip label={m.descripcion} withArrow>
                                  <div>
                                    <MediaThumb
                                      tipo={m.tipo}
                                      src={m.url ?? knowledgeMediaFileUrl(clientId, m.id)}
                                      alt={m.descripcion}
                                      size={48}
                                    />
                                  </div>
                                </Tooltip>
                                <Text size="xs" c="dimmed" lineClamp={2} ta="center">
                                  {m.descripcion}
                                </Text>
                              </Stack>
                            ))}
                          </Group>
                        )}
                      </Stack>
                      <Stack gap={2} align="flex-end" style={{ flex: 'none' }}>
                        <Text size="sm" fw={600} className="mono">
                          Puntaje {formatNumber(r.score, 4)}
                        </Text>
                        <Text size="xs" c="dimmed">
                          Semántica: {r.semantic_score == null ? <Dash /> : formatNumber(r.semantic_score, 3)}
                        </Text>
                        <Text size="xs" c="dimmed">
                          Léxica: {r.lexical_score == null ? <Dash /> : formatNumber(r.lexical_score, 3)}
                        </Text>
                      </Stack>
                    </Group>
                  </Paper>
                ))}
              </Stack>
            )}
          </Stack>
        )}
      </Stack>
    </Modal>
  );
}
