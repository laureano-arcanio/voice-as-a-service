import { Button, Group, Text, Textarea } from '@mantine/core';

/** Texto de la definicion con un sugerido de la plataforma (GET /variables/catalog → defaults).
 * `value` null = la definicion no lo trae: se muestra el sugerido y no se manda hasta que se edite o
 * se restaure. Vacío es un valor válido: no agrega nada. Deshabilitado hasta que carga el sugerido. */
export function SuggestedText({
  label,
  description,
  value,
  suggested,
  onChange,
  error,
  maxLength,
  minRows = 3,
}: {
  label: string;
  description?: string;
  value: string | null;
  /** '' mientras carga el catalogo. */
  suggested: string;
  onChange: (value: string) => void;
  error?: string;
  maxLength: number;
  minRows?: number;
}) {
  const loading = suggested === '';
  const shown = value ?? suggested;
  return (
    <div>
      <Group justify="space-between" align="flex-end" mb={4} wrap="nowrap">
        <Text size="sm" fw={600}>
          {label}
        </Text>
        <Button
          variant="default"
          size="compact-xs"
          disabled={loading || shown === suggested}
          onClick={() => onChange(suggested)}
        >
          Restaurar texto sugerido
        </Button>
      </Group>
      {description && (
        <Text size="xs" c="dimmed" mb={6}>
          {description}
        </Text>
      )}
      <Textarea
        aria-label={label}
        autosize
        minRows={minRows}
        maxRows={14}
        maxLength={maxLength}
        disabled={loading}
        value={shown}
        error={error}
        onChange={(e) => onChange(e.currentTarget.value)}
      />
    </div>
  );
}
