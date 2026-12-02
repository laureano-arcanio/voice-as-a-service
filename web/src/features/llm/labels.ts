import type { LlmConnection, LlmConnectionKind, LlmModel } from '@/api/types';

export const KIND_LABEL: Record<LlmConnectionKind, string> = {
  openai_compatible: 'OpenAI compatible',
  openrouter: 'OpenRouter',
  anthropic: 'Anthropic',
};

export const KIND_HELP: Record<LlmConnectionKind, string> = {
  openai_compatible: 'OpenAI, Groq, Together, DeepSeek o un servidor propio con API de OpenAI.',
  openrouter: 'Una sola clave para modelos de muchos proveedores.',
  anthropic: 'Claude, con la API nativa de Anthropic.',
};

/** Como pide el JSON el proveedor (lo detecta la prueba de la conexion). */
export const JSON_MODE_LABEL: Record<LlmConnection['json_mode'], string> = {
  json_schema: 'JSON estricto',
  json_object: 'JSON con esquema en el prompt',
  prompt: 'Esquema en el prompt',
};

/** El modelo propio de Atentina (servidor local): el default de todos los agentes y el respaldo. */
export const LOCAL_LABEL = 'atentina-conversational-v1';

/** "Mi OpenRouter · …a91f", para elegir una conexion en un selector. */
export const connectionLabel = (c: Pick<LlmConnection, 'name' | 'last4'>) =>
  c.last4 ? `${c.name} · …${c.last4}` : c.name;

/** El label de un modelo de Atentina por slug (el de la traza, el reporte y los selectores); sin catálogo, el slug. */
export const modelLabel = (
  slug: string | null | undefined,
  models: Pick<LlmModel, 'slug' | 'label'>[] = [],
): string => models.find((m) => m.slug === slug)?.label ?? slug ?? '';
