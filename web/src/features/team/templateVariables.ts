import { useMemo } from 'react';
import type { ClientTool } from '@/api/types';
import type { AgentDefinition } from '@/components/variables';
import { declaredInDefinition, useAgentDefinitions } from '@/components/variables';
import { useAgents } from '@/features/agents/api';
import { useTools } from '@/features/tools/api';
import { useAreaDefaults } from './api';

// Las variables que se ofrecen en cada {{n}} de una plantilla del área (whatsappDraft.ts): lo que da la
// plataforma, lo que trae el pre-call del agente, lo que asignan las herramientas de la conversación y lo que
// declaran los agentes. Las del post-call no se ofrecen: corre al terminar y no llega a una plantilla.

export interface TemplateVariable {
  name: string;
  /** Qué es y cuándo llega; '' si no se sabe. */
  detail: string;
}

export interface TemplateSources {
  /** Los nombres de `defaults.variables` (`GET /handoff-areas/defaults`): lo que da la plataforma. */
  platform: string[];
  /** Los agentes del cliente con su definición. */
  definitions: AgentDefinition[];
  /** Las herramientas del cliente. */
  tools: ClientTool[];
}

/** El nombre sirve como valor de un `{{n}}` (el servidor acepta cualquiera con esa forma). */
const NAME = /^[a-z][a-z0-9_]*$/;

/** Qué es cada nombre que da la plataforma. Uno desconocido va sin detalle. */
const PLATFORM_DETAIL: Record<string, string> = {
  area: 'El área a la que se deriva · siempre',
  persona: 'La persona que atiende · siempre',
  cliente: 'El teléfono de quien llama o escribe · «-» si es un número oculto',
  nombre: 'El nombre del contacto · «-» si no se conoce',
  resumen: 'El motivo de la derivación; lo arma el modelo al enviar (hasta 4 s)',
  horario: 'El horario del área · siempre',
};

const obj = (x: unknown): Record<string, unknown> | null =>
  x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : null;

/** Los `assign[].var` de una herramienta del cliente, en su orden. */
function assigns(tool: ClientTool | undefined): string[] {
  const raw = obj(tool?.definition)?.assign;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    const name = obj(item)?.var;
    return typeof name === 'string' ? [name] : [];
  });
}

/** El slug de la herramienta de un workflow (`workflows.pre_call.tool`). */
function workflowTool(definition: unknown, when: 'pre_call' | 'post_call'): string {
  const tool = obj(obj(obj(definition)?.workflows)?.[when])?.tool;
  return typeof tool === 'string' ? tool : '';
}

/** Las herramientas que usa el agente en la conversación (`tools[].tool`). */
function grantedTools(definition: unknown): string[] {
  const raw = obj(definition)?.tools;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    const slug = obj(item)?.tool;
    return typeof slug === 'string' ? [slug] : [];
  });
}

/**
 * Las variables de una plantilla, en orden y sin repetir (gana la primera): las de la plataforma, las del
 * pre-call de cada agente, las que asignan las herramientas de la conversación y las declaradas.
 */
export function templateVariables({ platform, definitions, tools }: TemplateSources): TemplateVariable[] {
  const bySlug = new Map(tools.map((t) => [t.slug, t]));
  const out: TemplateVariable[] = [];
  const seen = new Set<string>();
  const add = (name: unknown, detail: string) => {
    const n = typeof name === 'string' ? name.trim() : '';
    if (!NAME.test(n) || seen.has(n)) return;
    seen.add(n);
    out.push({ name: n, detail });
  };

  for (const name of platform) add(name, PLATFORM_DETAIL[name] ?? '');
  for (const agent of definitions) {
    const slug = workflowTool(agent.definition, 'pre_call');
    if (slug) for (const name of assigns(bySlug.get(slug))) add(name, `La asigna ${slug} · siempre`);
  }
  for (const agent of definitions)
    for (const slug of grantedTools(agent.definition))
      for (const name of assigns(bySlug.get(slug))) add(name, `La asigna ${slug} · sólo si ya corrió`);
  for (const agent of definitions)
    for (const v of declaredInDefinition(agent.definition))
      add(v.name, [v.description, `declarada por el agente ${agent.name}`].filter(Boolean).join(' · '));
  return out;
}

/** Lo que ofrece el campo: las del cliente de la sesión y las de su plataforma. */
export function useTemplateVariables(clientId: string | undefined): TemplateVariable[] {
  const defaults = useAreaDefaults();
  const definitions = useAgentDefinitions(useAgents(clientId).data);
  const tools = useTools(clientId).data;
  return useMemo(
    () => templateVariables({ platform: defaults.data?.variables ?? [], definitions, tools: tools ?? [] }),
    [defaults.data, definitions, tools],
  );
}
