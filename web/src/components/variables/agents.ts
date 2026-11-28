import { useQuery } from '@tanstack/react-query';
import { useMemo } from 'react';
import { api } from '@/api/client';
import { unwrap } from '@/api/request';
import type { DeclaredVariable } from './catalog';

// Variables que declaran los agentes del cliente (`definition.variables`), para ofrecerlas donde el catálogo
// no llega: los campos de una herramienta y los mensajes de un área de derivación.

const str = (x: unknown): string => (typeof x === 'string' ? x : x == null ? '' : String(x));

/** Un agente con su definición, como lo devuelve `useAgentDefinitions`. */
export interface AgentDefinition {
  id: string;
  name: string;
  definition: unknown;
}

/** Las `variables` de una definición de agente, en su orden y sin las filas sin nombre. */
export function declaredInDefinition(definition: unknown): DeclaredVariable[] {
  const raw = (definition as { variables?: unknown } | null | undefined)?.variables;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    const v = item as { name?: unknown; description?: unknown } | null;
    const name = str(v?.name).trim();
    return name ? [{ name, description: str(v?.description) }] : [];
  });
}

/**
 * Las definiciones de los agentes indicados (`GET /agents/{id}`, una por agente y compartidas por consulta).
 * La lista de agentes no trae la definición.
 */
export function useAgentDefinitions(agents: { id: string; name: string }[] | undefined): AgentDefinition[] {
  const refs = agents ?? [];
  const key = refs.map((a) => a.id).sort().join(',');
  const query = useQuery({
    queryKey: ['variables', 'agents', key],
    queryFn: () =>
      Promise.all(
        refs.map(async (a) => {
          const agent = await unwrap(
            api.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id: a.id } } }),
          );
          return { id: a.id, name: a.name, definition: agent.definition };
        }),
      ),
    enabled: refs.length > 0,
    staleTime: 5 * 60_000,
  });
  return useMemo(() => query.data ?? [], [query.data]);
}

/** Las variables declaradas por los agentes indicados, sin repetir (gana el primero), cada una con su agente. */
export function useAgentVariables(agents: { id: string; name: string }[] | undefined): DeclaredVariable[] {
  const definitions = useAgentDefinitions(agents);
  return useMemo(() => {
    const out: DeclaredVariable[] = [];
    const seen = new Set<string>();
    for (const agent of definitions) {
      for (const v of declaredInDefinition(agent.definition)) {
        if (seen.has(v.name)) continue;
        seen.add(v.name);
        out.push({
          name: v.name,
          kind: 'declared',
          description: [v.description, `del agente ${agent.name}`].filter(Boolean).join(' · '),
        });
      }
    }
    return out;
  }, [definitions]);
}
