import { useEffect, useState } from 'react';
import { ActionIcon, Button, Group, NumberInput, Select, Stack, Text, TextInput } from '@mantine/core';
import { useDebouncedValue } from '@mantine/hooks';
import { IconPlus, IconX } from '@tabler/icons-react';
import { useAnalysisFields, type AnalysisFieldInfo } from '@/features/agents/api';
import { MAX_FIELD_FILTERS, parseRow, rowToParam, type FieldRow } from './analysisFilters';

const OP_LABEL: Record<string, string> = {
  contains: 'contiene',
  eq: 'es',
  gte: 'desde',
  lte: 'hasta',
  present: 'tiene dato',
  empty: 'sin dato',
};

const OPS: Record<string, string[]> = {
  string: ['contains', 'eq', 'present', 'empty'],
  email: ['contains', 'eq', 'present', 'empty'],
  email_or_phone: ['contains', 'eq', 'present', 'empty'],
  phone: ['contains', 'present', 'empty'],
  integer: ['eq', 'gte', 'lte', 'present', 'empty'],
  boolean: ['eq', 'present', 'empty'],
  choice: ['eq', 'present', 'empty'],
};

const NO_VALUE = ['present', 'empty'];

function ValueInput({
  field,
  row,
  onChange,
}: {
  field: AnalysisFieldInfo;
  row: FieldRow;
  onChange: (value: string) => void;
}) {
  if (!row.op || NO_VALUE.includes(row.op)) return null;
  if (field.type === 'integer')
    return (
      <NumberInput
        aria-label="Valor"
        min={0}
        allowDecimal={false}
        allowNegative={false}
        value={row.value === '' ? '' : Number(row.value)}
        onChange={(v) => onChange(v === '' ? '' : String(v))}
        w={120}
      />
    );
  if (field.type === 'boolean' || field.type === 'choice') {
    const data =
      field.type === 'boolean'
        ? [
            { value: 'true', label: 'Sí' },
            { value: 'false', label: 'No' },
          ]
        : field.options;
    return (
      <Select
        aria-label="Valor"
        data={data}
        value={row.value || null}
        onChange={(v) => onChange(v ?? '')}
        allowDeselect={false}
        w={180}
      />
    );
  }
  return (
    <TextInput
      aria-label="Valor"
      value={row.value}
      onChange={(e) => onChange(e.currentTarget.value)}
      maxLength={200}
      w={200}
    />
  );
}

/** Datos del análisis del agente elegido como filtro: filas dato + operador + valor, en AND. El estado vive en la
 * URL (`fields`); el texto se emite con debounce. Se monta con `key={agentId}`: cambiar de agente lo reinicia. */
export function AnalysisFieldFilters({
  agentId,
  fields,
  onChange,
}: {
  agentId: string | null;
  fields: string[];
  onChange: (fields: string[]) => void;
}) {
  const catalog = useAnalysisFields(agentId);
  const [rows, setRows] = useState<FieldRow[]>(() => fields.map(parseRow));
  const serialized = rows.map(rowToParam).filter((p): p is string => p !== null);
  const [debounced] = useDebouncedValue(serialized.join('\n'), 400);

  useEffect(() => {
    const next = debounced ? debounced.split('\n') : [];
    if (next.join('\n') !== fields.join('\n')) onChange(next);
    // Solo reacciona al valor ya estable de las filas.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced]);

  const list = catalog.data ?? [];
  if (!agentId || list.length === 0) return null;
  const byName = new Map(list.map((f) => [f.name, f]));
  const current = list.filter((f) => f.current);
  const old = list.filter((f) => !f.current);
  const names = [
    { group: 'Versión vigente', items: current.map((f) => ({ value: f.name, label: f.label })) },
    ...(old.length
      ? [{ group: 'Versiones anteriores', items: old.map((f) => ({ value: f.name, label: f.label })) }]
      : []),
  ].filter((g) => g.items.length > 0);

  const patch = (i: number, change: Partial<FieldRow>) =>
    setRows((prev) => prev.map((r, j) => (j === i ? { ...r, ...change } : r)));

  return (
    <Stack gap="xs" mt="sm">
      <Text size="sm" fw={500}>
        Datos del análisis
      </Text>
      {rows.map((row, i) => {
        const field = row.name ? byName.get(row.name) : undefined;
        return (
          <Group key={i} gap="sm" align="center" wrap="wrap">
            <Select
              aria-label="Dato"
              placeholder="Dato"
              data={names}
              value={row.name}
              onChange={(v) => patch(i, { name: v, op: null, value: '' })}
              allowDeselect={false}
              searchable
              w={220}
            />
            {field && (
              <Select
                aria-label="Operador"
                data={OPS[field.type].map((op) => ({ value: op, label: OP_LABEL[op] }))}
                value={row.op}
                onChange={(v) => patch(i, { op: v, value: '' })}
                allowDeselect={false}
                w={150}
              />
            )}
            {field && <ValueInput field={field} row={row} onChange={(value) => patch(i, { value })} />}
            <ActionIcon
              variant="subtle"
              color="gray"
              aria-label="Quitar dato"
              onClick={() => setRows((prev) => prev.filter((_, j) => j !== i))}
            >
              <IconX size={16} />
            </ActionIcon>
          </Group>
        );
      })}
      <Group gap="sm">
        <Button
          variant="subtle"
          size="compact-sm"
          leftSection={<IconPlus size={14} />}
          disabled={rows.length >= MAX_FIELD_FILTERS}
          onClick={() => setRows((prev) => [...prev, { name: null, op: null, value: '' }])}
        >
          Agregar dato
        </Button>
        {old.length > 0 && (
          <Text size="xs" c="dimmed">
            Los datos de versiones anteriores solo traen las conversaciones que los guardaron con ese nombre.
          </Text>
        )}
      </Group>
    </Stack>
  );
}
