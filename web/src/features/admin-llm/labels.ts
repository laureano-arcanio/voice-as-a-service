import type { ModelTask, Reasoning, ServerKind } from './api';

export const TASK_LABEL: Record<ModelTask, string> = {
  chat: 'Conversación',
  embedding: 'Embeddings',
};

export const TASK_HELP: Record<ModelTask, string> = {
  chat: 'Contesta los agentes y la extracción de datos.',
  embedding: 'Lo usa la búsqueda de la base de conocimiento para buscar por significado; es uno solo para todos los clientes.',
};

export const SERVER_KIND_LABEL: Record<ServerKind, string> = {
  openai_compatible: 'OpenAI compatible',
  openrouter: 'OpenRouter',
};

export const SERVER_KIND_HELP: Record<ServerKind, string> = {
  openai_compatible: 'El vLLM propio (host interno) u otro servidor con la API de OpenAI.',
  openrouter: 'Muchos proveedores con una sola key. Sus medidas solo las usan los clientes habilitados.',
};

/** Cómo acepta el razonamiento la plantilla del modelo (app/llm/spec.py). */
export const REASONING_LABEL: Record<Reasoning, string> = {
  template: 'Plantilla del modelo (enable_thinking)',
  effort: 'Esfuerzo de razonamiento (reasoning_effort)',
  none: 'Sin razonamiento',
};

export const REASONING_HELP: Record<Reasoning, string> = {
  template: 'Lo prende con `chat_template_kwargs`: los defaults con razonamiento se aplican cuando queda prendido.',
  effort: 'El esfuerzo se elige con `reasoning_effort` y viaja entre los parámetros del modelo.',
  none: 'El modelo no razona: no se le manda nada de eso.',
};
