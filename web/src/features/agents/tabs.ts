import { type Part, PARTS } from './draft';

/** Las pestañas del agente: las de edicion (PARTS) y las pantallas propias. */
export type Tab = Part | 'versiones' | 'evals' | 'probar' | 'link' | 'chatweb';

export const TABS: Tab[] = [...PARTS, 'versiones', 'evals', 'probar', 'link', 'chatweb'];

/** La pestaña del path `/agents/:id/<pestaña>`: el índice es Prompt y un sufijo desconocido, también. */
export function tabFromPath(path: string | undefined): Tab {
  const seg = (path ?? '').split('/').filter(Boolean)[0];
  return seg && (TABS as string[]).includes(seg) ? (seg as Tab) : 'prompt';
}
