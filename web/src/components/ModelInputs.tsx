import { Badge, Code, Group, Stack, Text } from '@mantine/core';
import { useState } from 'react';

import type { components } from '@/api/schema';
import { useVariableCatalog } from '@/components/variables';

import { CollapsibleCard } from './CollapsibleCard';

type ModelTool = components['schemas']['ModelToolOut'];
export type ModelChannel = 'voice' | 'whatsapp' | 'webchat';

/** Herramientas tal como las ve el modelo: origen, descripción y parámetros plegados. Solo lectura. */
export function ModelToolsList({ tools }: { tools: ModelTool[] }) {
  if (tools.length === 0) {
    return (
      <Text size="sm" c="dimmed">
        Sin herramientas.
      </Text>
    );
  }
  return (
    <Stack gap="xs">
      {tools.map((t) => (
        <div key={`${t.origin}:${t.name}`}>
          <Group gap="xs">
            <Code>{t.name}</Code>
            <Badge variant="light" color={t.origin === 'platform' ? 'gray' : 'blue'}>
              {t.origin === 'platform' ? 'Plataforma' : 'Tuya'}
            </Badge>
          </Group>
          <Text size="sm" mt={4}>
            {t.description}
          </Text>
          <details>
            <summary>
              <Text span size="xs" c="dimmed">
                Parámetros
              </Text>
            </summary>
            <pre className="code">{JSON.stringify(t.parameters, null, 2)}</pre>
          </details>
        </div>
      ))}
    </Stack>
  );
}

/** Textos fijos de la plataforma que recibe el modelo en este canal (catálogo de variables). */
export function ProtocolList({ channel }: { channel: ModelChannel }) {
  const { data } = useVariableCatalog();
  const items = (data?.protocol ?? []).filter((p) => p.channels.includes(channel));
  if (items.length === 0) return null;
  return (
    <Stack gap="xs">
      <Text size="sm" fw={600}>
        Protocolo de la plataforma
      </Text>
      <Text size="xs" c="dimmed">
        Textos fijos que el modelo recibe en este canal; no se editan. Lo que va entre &lt;ángulos&gt; se completa en
        cada caso.
      </Text>
      {items.map((p) => (
        <div key={p.key}>
          <Text size="xs" c="dimmed">
            {p.label}
          </Text>
          <pre className="code">{p.text}</pre>
        </div>
      ))}
    </Stack>
  );
}

/** Lo que recibió el modelo en una conversación: prompt, herramientas del último turno y protocolo. */
export function ModelInputsCard({
  system,
  tools,
  channel,
}: {
  system: string;
  tools: ModelTool[] | null | undefined;
  channel: ModelChannel;
}) {
  const [open, setOpen] = useState(false);
  return (
    <CollapsibleCard title="Lo que recibe el modelo" opened={open} onToggle={() => setOpen((x) => !x)}>
      <Stack gap="md">
        <Stack gap="xs">
          <Text size="sm" fw={600}>
            Prompt de sistema
          </Text>
          <pre className="code">{system}</pre>
        </Stack>
        <Stack gap="xs">
          <Text size="sm" fw={600}>
            Herramientas del último turno
          </Text>
          {tools ? (
            <ModelToolsList tools={tools} />
          ) : (
            <Text size="sm" c="dimmed">
              Esta conversación es anterior al registro de herramientas.
            </Text>
          )}
        </Stack>
        <ProtocolList channel={channel} />
      </Stack>
    </CollapsibleCard>
  );
}
