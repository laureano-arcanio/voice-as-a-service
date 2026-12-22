/** Texto de una plantilla de WhatsApp tal como la ve la persona, armado con sus componentes de Meta y los valores enviados. */

export interface TemplateParam {
  name?: string | null;
  value?: string;
}
export interface TemplateInfo {
  name: string;
  language: string;
  components: Record<string, unknown>[];
}

/** La plantilla por nombre e idioma; sin idioma (envíos viejos), la primera con ese nombre. */
export function findTemplate<T extends { name: string; language: string }>(
  list: T[] | undefined,
  name: string,
  language?: string | null,
): T | undefined {
  const same = (list ?? []).filter((t) => t.name === name);
  return (
    (language ? same.find((t) => t.language === language) : undefined) ?? (language ? undefined : same[0])
  );
}

const textOf = (components: Record<string, unknown>[], type: string): string => {
  const c = components.find((x) => String(x.type).toUpperCase() === type);
  return typeof c?.text === 'string' ? c.text : '';
};

/** HEADER (texto) + BODY + FOOTER. Los valores van en el cuerpo (`{{n}}` = parámetro n); el `{{n}}` sin valor queda a la vista. */
export function renderTemplate(components: Record<string, unknown>[], params: TemplateParam[]): string {
  const body = textOf(components, 'BODY').replace(/\{\{(\d+)\}\}/g, (all, n: string) => {
    const v = params[Number(n) - 1]?.value;
    return v == null ? all : v;
  });
  return [textOf(components, 'HEADER'), body, textOf(components, 'FOOTER')].filter(Boolean).join('\n\n');
}
