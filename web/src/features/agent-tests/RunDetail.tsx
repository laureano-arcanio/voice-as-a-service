import { Alert, Badge, Button, Card, Divider, Group, Stack, Text, Title } from '@mantine/core';
import { IconArrowLeft, IconFlag } from '@tabler/icons-react';
import { useState } from 'react';
import { CollapsibleCard } from '@/components/CollapsibleCard';
import { ErrorAlert } from '@/components/QueryState';
import { formatDateTime, formatDuration } from '@/lib/format';
import {
  caseResults,
  describeCheck,
  fallbackCount,
  isFinished,
  passColor,
  runOverview,
  useTestRun,
  variantLabel,
  type CaseResult,
  type Check,
  type TestRun,
} from './api';
import { VariantLines } from './RunOverview';
import { VariantBlock } from './RunResults';
import { RunStatus } from './RunStatus';

/** Los chequeos del caso tal como quedaron en la corrida. */
const caseChecks = (run: TestRun, caseId: string): Check[] =>
  ((run.cases ?? []).find((c) => String(c.id) === caseId)?.checks as Check[] | undefined) ?? [];

/** Una variante que no es la publicada rinde menos que la publicada (la regla de la comparación). */
const isWorse = (item: CaseResult, key: string) => {
  const published = item.variants.find((v) => v.key === 'publicada');
  const v = item.variants.find((x) => x.key === key);
  return key !== 'publicada' && !!v && !!published && v.passed < published.passed;
};

function CaseCard({ run, item, initial }: { run: TestRun; item: CaseResult; initial: boolean }) {
  const [opened, setOpened] = useState(initial);
  const checks = caseChecks(run, item.case_id);
  const labels = Object.fromEntries((run.variants ?? []).map((v) => [String(v.key), v.label as string | undefined]));
  const extra = (
    <Group gap={6} wrap="wrap">
      {item.variants.map((v) => (
        <Group key={v.key} gap={4} wrap="nowrap">
          {item.variants.length > 1 && (
            <Text size="xs" c="dimmed">
              {variantLabel(v.key, labels[v.key] ?? v.label)}
            </Text>
          )}
          <Badge color={passColor(v.passed, v.total)}>
            pasa {v.passed}/{v.total}
          </Badge>
          {isWorse(item, v.key) && <Badge color="red">empeora</Badge>}
          {fallbackCount(v) > 0 && <Badge color="orange">{fallbackCount(v)} respaldo</Badge>}
        </Group>
      ))}
      {item.known_failure && (
        <Badge color="gray" leftSection={<IconFlag size={10} />}>
          Falla conocida
        </Badge>
      )}
    </Group>
  );
  return (
    <CollapsibleCard title={item.name || 'Caso'} extra={extra} opened={opened} onToggle={() => setOpened((o) => !o)}>
      <Stack gap="sm">
        {checks.length > 0 && (
          <div>
            <Text size="xs" c="dimmed" mb={2}>
              Chequeos
            </Text>
            {checks.map((c, i) => (
              <Text key={i} size="sm">
                · {describeCheck(c)}
              </Text>
            ))}
          </div>
        )}
        {item.variants.map((v) => (
          <div key={v.key}>
            <Divider mb="sm" />
            <VariantBlock variant={{ ...v, label: v.label ?? labels[v.key] }} />
          </div>
        ))}
      </Stack>
    </CollapsibleCard>
  );
}

/** El detalle de una corrida: encabezado con estado y resultado por variante, y un plegable por caso. */
export function RunDetail({ agentId, runId, onBack }: { agentId: string; runId: string; onBack: () => void }) {
  const query = useTestRun(agentId, runId);
  const run = query.data;
  const results = caseResults(run);
  const overview = run ? runOverview(run) : [];
  const anyFallback = overview.some((v) => v.fallbacks > 0);
  const seconds =
    run?.started_at && run.finished_at
      ? (new Date(run.finished_at).getTime() - new Date(run.started_at).getTime()) / 1000
      : null;

  return (
    <Stack gap="md">
      <Group>
        <Button variant="subtle" size="compact-sm" leftSection={<IconArrowLeft size={14} />} onClick={onBack}>
          Corridas
        </Button>
      </Group>
      {query.isError && <ErrorAlert error={query.error} onRetry={() => void query.refetch()} />}
      {run && (
        <>
          <Card withBorder>
            <Stack gap="sm">
              <Group justify="space-between" wrap="wrap">
                <Title order={5}>Corrida del {formatDateTime(run.created_at)}</Title>
                <Text size="xs" c="dimmed">
                  {run.cases?.length ?? 0} × {run.repetitions}
                  {seconds ? ` · ${formatDuration(seconds)}` : ''}
                </Text>
              </Group>
              <RunStatus agentId={agentId} run={run} />
              <VariantLines overview={overview} />
              {anyFallback && (
                <Alert color="orange">
                  Parte de las respuestas las contestó el respaldo local, no el modelo configurado.
                </Alert>
              )}
            </Stack>
          </Card>
          {!isFinished(run.status) && (
            <Text size="sm" c="dimmed">
              Las respuestas aparecen al terminar.
            </Text>
          )}
          {isFinished(run.status) &&
            results.map((item) => (
              <CaseCard key={item.case_id} run={run} item={item} initial={results.length === 1} />
            ))}
          {isFinished(run.status) && results.length === 0 && run.status !== 'failed' && (
            <Text size="sm" c="dimmed">
              Esta corrida no guardó resultados.
            </Text>
          )}
        </>
      )}
    </Stack>
  );
}
