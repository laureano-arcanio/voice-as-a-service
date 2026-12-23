import type { Definition } from '@/api/types';

// Vista tipada (y tolerante) de la definicion de un agente: app/conversation/models.py, clase Workflow.

export interface FieldSpec {
  name: string;
  label: string;
  description: string;
  type: string;
  options: string[] | null;
}

export interface VariableSpec {
  name: string;
  default: string;
  description: string;
}

export interface WorkflowView {
  id: string;
  version: number | null;
  /** Tu propio agente (definition.external). */
  external: boolean;
  agent: { name: string; language: string; voice: string | null };
  recordAudio: boolean;
  /** WhatsApp: ventana de contexto temporal (minutos sin mensaje del contacto para abrir otra
   * conversacion). null = el default global del servidor (1440 min = 24 hs). */
  waSessionMinutes: number | null;
  /** Etapas del LLM (workflow.llm); vacio = siempre el servidor propio. */
  llm: { fromTurn: number; connection: string | null; model: string }[];
  /** Lo que va al LLM tal cual, con sus {{variables}}. */
  prompt: string;
  firstMessage: string;
  firstMessageAudio: boolean;
  firstMessageDelayMs: number;
  /** Variables declaradas, en el orden en que se guardaron. */
  variables: VariableSpec[];
  summary: boolean;
  /** System message del extractor (analysis.prompt); '' = el de la plataforma. */
  analysisPrompt: string;
  /** `analysis.instructions` (deprecado): se suma al default mientras el prompt esté vacío. */
  analysisInstructions: string;
  fields: FieldSpec[];
  /** Herramientas del cliente (APIs y codigo), por slug. */
  clientTools: { tool: string }[];
  /** Base de conocimiento (docs/features/CONOCIMIENTO.md); null si no tiene bloque. */
  knowledge: {
    bases: string[];
    when: string;
    mediaWhen: string;
    maxResults: number;
    gaps: { enabled: boolean; base: string | null; instructions: string };
  } | null;
}

const obj = (x: unknown): Record<string, unknown> =>
  x && typeof x === 'object' && !Array.isArray(x) ? (x as Record<string, unknown>) : {};
const str = (x: unknown): string => (typeof x === 'string' ? x : x == null ? '' : String(x));

/** Un default de variable tal como se editó: número o booleano se muestran igual. */
const value = (x: unknown): string =>
  typeof x === 'string' ? x : typeof x === 'number' || typeof x === 'boolean' ? String(x) : '';

export function readWorkflow(d: Definition): WorkflowView {
  const agent = obj(d.agent);
  const analysis = obj(d.analysis);
  const knowledge = d.knowledge != null && typeof d.knowledge === 'object' ? obj(d.knowledge) : null;
  const gaps = knowledge ? obj(knowledge.gaps) : {};
  const fields = (Array.isArray(analysis.fields) ? analysis.fields : []).map((raw): FieldSpec => {
    const f = obj(raw);
    return {
      name: str(f.name),
      label: str(f.label),
      description: str(f.description),
      type: str(f.type) || 'string',
      options: Array.isArray(f.options) ? f.options.map(str) : null,
    };
  });
  return {
    id: str(d.id),
    version: typeof d.version === 'number' ? d.version : null,
    external: d.external != null && typeof d.external === 'object',
    agent: {
      name: str(agent.name),
      language: str(agent.language),
      voice: agent.voice ? str(agent.voice) : null,
    },
    recordAudio: d.record_audio === true,
    waSessionMinutes: typeof d.wa_session_minutes === 'number' ? d.wa_session_minutes : null,
    llm: (Array.isArray(obj(d.llm).stages) ? (obj(d.llm).stages as unknown[]) : []).map((raw) => {
      const st = obj(raw);
      return {
        fromTurn: typeof st.from_turn === 'number' ? st.from_turn : 1,
        connection: typeof st.connection === 'string' && st.connection ? st.connection : null,
        model: str(st.model),
      };
    }),
    prompt: str(d.prompt),
    firstMessage: str(d.first_message),
    firstMessageAudio: d.first_message_audio === true,
    firstMessageDelayMs: typeof d.first_message_delay_ms === 'number' ? d.first_message_delay_ms : 200,
    variables: (Array.isArray(d.variables) ? d.variables : []).map((raw): VariableSpec => {
      const v = obj(raw);
      return { name: str(v.name), default: value(v.default), description: str(v.description) };
    }),
    summary: analysis.summary !== false,
    analysisPrompt: str(analysis.prompt),
    analysisInstructions: str(analysis.instructions),
    fields,
    clientTools: (Array.isArray(d.tools) ? d.tools : [])
      .filter((raw) => obj(raw).tool != null)
      .map((raw) => ({ tool: str(obj(raw).tool) })),
    knowledge: knowledge
      ? {
          bases: (Array.isArray(knowledge.bases) ? knowledge.bases : []).map(str),
          when: str(knowledge.when),
          mediaWhen: str(knowledge.media_when),
          maxResults: typeof knowledge.max_results === 'number' ? knowledge.max_results : 3,
          gaps: {
            enabled: gaps.enabled === true,
            base: typeof gaps.base === 'string' && gaps.base ? gaps.base : null,
            instructions: str(gaps.instructions),
          },
        }
      : null,
  };
}

/** JSON indentado para el editor. */
export function toJsonText(d: unknown): string {
  return JSON.stringify(d, null, 2);
}
