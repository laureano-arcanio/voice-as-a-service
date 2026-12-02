import type { LlmModel, LlmParamSpec } from '@/api/types';

/** El modelo default de la plataforma: el primero de la lista (GET /llm/models lo pone primero). */
export const defaultModel = (models: LlmModel[]): LlmModel | undefined =>
  models.find((m) => m.is_default) ?? models[0];

/** Defaults efectivos del modelo: los suyos y, si no los pisa, los del razonamiento prendido (como
 * `_local_defaults` de GET /llm/params). */
export const modelDefaults = (
  m: Pick<LlmModel, 'defaults' | 'thinking_defaults'>,
): Record<string, unknown> => {
  const base = m.defaults ?? {};
  const thinking = Object.entries(m.thinking_defaults ?? {}).filter(([k]) => !(k in base));
  return { ...base, ...Object.fromEntries(thinking) };
};

/** Los parámetros que acepta el modelo, con su spec del catálogo de la UI. */
export const modelSpecs = (
  m: Pick<LlmModel, 'params'>,
  all: Map<string, LlmParamSpec>,
): LlmParamSpec[] =>
  m.params.flatMap((name) => {
    const spec = all.get(name);
    return spec ? [spec] : [];
  });
