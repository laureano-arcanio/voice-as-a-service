/** Filtro por los datos del análisis (docs/features/FILTRO_ANALISIS.md): `f=nombre:operador[:valor]` repetido en la URL. */
export const MAX_FIELD_FILTERS = 5;

export interface FieldRow {
  name: string | null;
  op: string | null;
  value: string;
}

export function readFields(params: URLSearchParams): string[] {
  return params.getAll('f').slice(0, MAX_FIELD_FILTERS);
}

export function writeFields(next: URLSearchParams, fields: string[]) {
  next.delete('f');
  for (const f of fields) next.append('f', f);
}

export function parseRow(raw: string): FieldRow {
  const [name, op, ...rest] = raw.split(':');
  return { name: name || null, op: op || null, value: rest.join(':') };
}

/** La fila como parámetro `field`, o null si todavía le falta el dato, el operador o el valor. */
export function rowToParam(r: FieldRow): string | null {
  if (!r.name || !r.op) return null;
  if (r.op === 'present' || r.op === 'empty') return `${r.name}:${r.op}`;
  return r.value === '' ? null : `${r.name}:${r.op}:${r.value}`;
}

/** Lo que el hook pasa a la API: solo con un agente elegido (el servidor lo exige). */
export function fieldParam(agent: string | null, fields: string[]): string[] | undefined {
  return agent && fields.length ? fields : undefined;
}
