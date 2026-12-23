import {
  Alert,
  Anchor,
  Button,
  Group,
  MultiSelect,
  NumberInput,
  Select,
  Stack,
  Switch,
  Text,
} from '@mantine/core';
import { Link } from 'react-router';
import type { FieldError } from '@/api/errors';
import type { components } from '@/api/schema';
import { QueryState } from '@/components/QueryState';
import { useVariableCatalog } from '@/components/variables';
import { useKnowledgeBases } from '@/features/knowledge/api';
import {
  type Draft,
  hasAnalysis,
  KNOWLEDGE_DEFAULTS,
  type KnowledgeDraft,
  KNOWLEDGE_MAX_RESULTS,
  MAX_INSTRUCTIONS,
  MAX_KNOWLEDGE_BASES,
  MAX_KNOWLEDGE_MEDIA_WHEN,
  MAX_KNOWLEDGE_WHEN,
} from './draft';
import { SuggestedText } from './SuggestedText';

type KnowledgeBase = components['schemas']['KnowledgeBaseOut'];

/** Mensaje del error de la ruta (del guardado), o undefined. */
const errorAt = (errors: FieldError[], path: string) => errors.find((e) => e.path === path)?.message;

const baseLabel = (b: KnowledgeBase) => `${b.name} (${b.slug})`;

/** Base de conocimiento del agente (docs/features/CONOCIMIENTO.md): las bases del cliente y los huecos.
 * Sin ninguna base elegida no se guarda el bloque `knowledge`. */
export function KnowledgeSection({
  draft,
  update,
  clientId,
  errors = [],
}: {
  draft: Draft;
  update: (fn: (d: Draft) => Draft) => void;
  clientId: string;
  /** Errores del servidor (guardado), con su ruta: van en cada campo. */
  errors?: FieldError[];
}) {
  const bases = useKnowledgeBases(clientId);
  const defaults = useVariableCatalog().data?.defaults;
  const k = draft.knowledge;
  const set = (fn: (k: KnowledgeDraft) => KnowledgeDraft) =>
    update((d) => ({ ...d, knowledge: fn(d.knowledge) }));
  const setGaps = (patch: Partial<KnowledgeDraft['gaps']>) =>
    set((x) => ({ ...x, gaps: { ...x.gaps, ...patch } }));
  const knowledgeLink = '/knowledge';

  return (
    <QueryState query={bases}>
      {(list) => {
        const bySlug = new Map(list.map((b) => [b.slug, b]));
        const missing = k.bases
          .map((slug, i) => ({ slug, i }))
          .filter(({ slug }) => !bySlug.has(slug));
        if (!list.length && !k.bases.length)
          return (
            <Text size="sm" c="dimmed">
              Todavía no hay bases de conocimiento.{' '}
              <Anchor component={Link} to={knowledgeLink} inherit>
                Creá una en Conocimiento
              </Anchor>{' '}
              (con lo que tu empresa responde: precios, horarios, requisitos) y elegila acá.
            </Text>
          );
        const hasBase = k.bases.length > 0;
        const selectedBases = k.bases.flatMap((slug) => {
          const b = bySlug.get(slug);
          return b ? [b] : [];
        });
        const gapBaseOptions = selectedBases.map((b) => ({ value: b.slug, label: baseLabel(b) }));
        if (k.gaps.base && !gapBaseOptions.some((o) => o.value === k.gaps.base))
          gapBaseOptions.push({ value: k.gaps.base, label: k.gaps.base });
        const hasMedia = selectedBases.some((b) => b.has_media);
        const needsAnalysis = !hasAnalysis(draft.analysis);

        return (
          <Stack gap="sm">
            <MultiSelect
              label="Bases de conocimiento"
              description={
                <>
                  Las que el agente puede consultar. Hasta {MAX_KNOWLEDGE_BASES}.{' '}
                  <Anchor component={Link} to={knowledgeLink} inherit>
                    Ver las bases
                  </Anchor>
                </>
              }
              placeholder={hasBase ? undefined : 'Elegí bases'}
              data={list.map((b) => ({ value: b.slug, label: baseLabel(b) }))}
              value={k.bases.filter((s) => bySlug.has(s))}
              onChange={(slugs) =>
                set((x) => ({
                  ...x,
                  bases: [
                    ...x.bases.filter((s) => (bySlug.has(s) ? slugs.includes(s) : true)),
                    ...slugs.filter((s) => !x.bases.includes(s)),
                  ],
                  gaps: {
                    ...x.gaps,
                    base: x.gaps.base && !slugs.includes(x.gaps.base) ? null : x.gaps.base,
                  },
                }))
              }
              searchable
              clearable
              maxValues={MAX_KNOWLEDGE_BASES}
              error={errorAt(errors, 'knowledge.bases')}
            />
            {missing.map(({ slug, i }) => (
              <Alert key={slug} color="yellow" title={`La base ${slug} ya no existe`}>
                <Group justify="space-between" gap="xs">
                  <Text size="sm">
                    {errorAt(errors, `knowledge.bases.${i}`) ?? 'Se borró en Conocimiento.'} Sacala para poder
                    guardar.
                  </Text>
                  <Button
                    size="compact-sm"
                    variant="subtle"
                    color="red"
                    onClick={() => set((x) => ({ ...x, bases: x.bases.filter((s) => s !== slug) }))}
                  >
                    Sacar
                  </Button>
                </Group>
              </Alert>
            ))}
            {hasBase && (
              <>
                <SuggestedText
                  label="Cuándo buscar"
                  description="Va en la descripción de search_knowledge: cuándo tiene que usarla el modelo. Vacío: solo la descripción de la herramienta."
                  value={k.when}
                  suggested={defaults?.knowledge_when ?? ''}
                  maxLength={MAX_KNOWLEDGE_WHEN}
                  minRows={2}
                  error={errorAt(errors, 'knowledge.when')}
                  onChange={(when) => set((x) => ({ ...x, when }))}
                />
                {hasMedia && (
                  <SuggestedText
                    label="Cuándo mandar fotos y videos"
                    description="Va en la descripción de send_media: cuándo conviene mandar las fotos o videos de la base (solo WhatsApp y chat web). Vacío: solo la descripción de la herramienta."
                    value={k.mediaWhen}
                    suggested={defaults?.knowledge_media_when ?? ''}
                    maxLength={MAX_KNOWLEDGE_MEDIA_WHEN}
                    minRows={2}
                    error={errorAt(errors, 'knowledge.media_when')}
                    onChange={(mediaWhen) => set((x) => ({ ...x, mediaWhen }))}
                  />
                )}
                <NumberInput
                  label="Resultados por búsqueda"
                  description={`Cuántas respuestas devuelve cada búsqueda (1 a ${KNOWLEDGE_MAX_RESULTS}). Vacío: ${KNOWLEDGE_DEFAULTS.maxResults}.`}
                  value={k.maxResults}
                  onChange={(v) =>
                    set((x) => ({
                      ...x,
                      maxResults:
                        typeof v === 'number'
                          ? Math.min(KNOWLEDGE_MAX_RESULTS, Math.max(1, Math.round(v)))
                          : KNOWLEDGE_DEFAULTS.maxResults,
                    }))
                  }
                  min={1}
                  max={KNOWLEDGE_MAX_RESULTS}
                  allowDecimal={false}
                  error={errorAt(errors, 'knowledge.max_results')}
                  maw={260}
                />
                <Switch
                  label="Registrar las preguntas sin respuesta (huecos)"
                  description={
                    needsAnalysis
                      ? 'El análisis al terminar las detecta: activá el resumen o un dato en la pestaña Análisis.'
                      : 'El análisis al terminar guarda las preguntas que el agente no supo responder o derivó, para que el equipo las revise y las convierta en entradas.'
                  }
                  checked={k.gaps.enabled}
                  disabled={needsAnalysis && !k.gaps.enabled}
                  onChange={(e) => setGaps({ enabled: e.currentTarget.checked })}
                />
                {errorAt(errors, 'knowledge.gaps.enabled') && (
                  <Text size="xs" c="red">
                    {errorAt(errors, 'knowledge.gaps.enabled')}
                  </Text>
                )}
                {k.gaps.enabled && (
                  <>
                    {needsAnalysis && (
                      <Text size="xs" c="orange.8">
                        Los huecos necesitan el análisis al terminar: activá un resumen o un dato en la
                        pestaña Análisis.
                      </Text>
                    )}
                    <Select
                      label="Base sugerida para los huecos"
                      description="Dónde se propone guardar la respuesta de cada hueco. Vacío: la primera base del agente."
                      placeholder="La primera base"
                      data={gapBaseOptions}
                      value={k.gaps.base}
                      onChange={(base) => setGaps({ base })}
                      clearable
                      error={errorAt(errors, 'knowledge.gaps.base')}
                      maw={360}
                    />
                    <SuggestedText
                      label="Instrucciones de los huecos"
                      description="Se suman al prompt del análisis: qué preguntas registrar y cómo escribirlas. Vacío: no se agrega nada."
                      value={k.gaps.instructions}
                      suggested={defaults?.gaps_instructions ?? ''}
                      maxLength={MAX_INSTRUCTIONS}
                      error={errorAt(errors, 'knowledge.gaps.instructions')}
                      onChange={(instructions) => setGaps({ instructions })}
                    />
                  </>
                )}
              </>
            )}
          </Stack>
        );
      }}
    </QueryState>
  );
}
