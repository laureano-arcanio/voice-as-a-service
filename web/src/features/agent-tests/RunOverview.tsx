import { Badge, Group, Stack, Text } from '@mantine/core';
import { passColor, type VariantOverview } from './api';

/** Una línea por variante de la corrida: nombre, modelos que contestaron y `pasa X/N` (docs/features/CASOS_DE_PRUEBA.md). */
export function VariantLines({ overview }: { overview: VariantOverview[] }) {
  if (!overview.length) return <Text size="sm" c="dimmed">–</Text>;
  return (
    <Stack gap={4}>
      {overview.map((v) => (
        <Group key={v.key} gap="xs" wrap="wrap" data-testid="variant-line">
          <Text size="sm" fw={500}>
            {v.name}
          </Text>
          {v.models.length > 0 && (
            <Text size="xs" c="dimmed">
              {v.models.join(', ')}
            </Text>
          )}
          {v.passed !== null && (
            <Badge color={passColor(v.passed, v.total)}>
              pasa {v.passed}/{v.total}
            </Badge>
          )}
          {v.fallbacks > 0 && <Badge color="orange">{v.fallbacks} respaldo</Badge>}
        </Group>
      ))}
    </Stack>
  );
}
