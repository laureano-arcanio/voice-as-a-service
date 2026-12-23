export const MAX_MEDIA_PER_ENTRY = 5;
export const MAX_MEDIA_DESCRIPTION = 200;

/** Un archivo elegido o arrastrado que todavía no se subió (vive en el modal hasta Guardar). */
export interface PendingMedia {
  key: string;
  file: File;
  description: string;
  preview: string;
}

let seq = 0;

function previewOf(file: File): string {
  if (typeof URL.createObjectURL !== 'function') return '';
  try {
    return URL.createObjectURL(file);
  } catch {
    return '';
  }
}

/** Arma los pendientes de los archivos elegidos (miniaturas locales con object URLs). */
export function createPendingMedia(files: File[]): PendingMedia[] {
  return files.map((file) => {
    seq += 1;
    return { key: `pend-${seq}`, file, description: '', preview: previewOf(file) };
  });
}

export function revokePendingMedia(item: PendingMedia): void {
  if (!item.preview || typeof URL.revokeObjectURL !== 'function') return;
  try {
    URL.revokeObjectURL(item.preview);
  } catch {
    // sin URL que liberar
  }
}

export function missingPendingDescriptions(items: PendingMedia[]): boolean {
  return items.some((i) => !i.description.trim());
}

export interface PendingUploadResult {
  uploaded: PendingMedia[];
  failed: PendingMedia | null;
  error: unknown;
}

/** Sube los pendientes en orden; si uno falla, corta y devuelve los ya subidos y el que falló. */
export async function uploadPendingMedia({
  slug,
  entryId,
  items,
  upload,
}: {
  slug: string;
  entryId: string;
  items: PendingMedia[];
  upload: (args: { slug: string; entryId: string; file: File; description: string }) => Promise<unknown>;
}): Promise<PendingUploadResult> {
  const uploaded: PendingMedia[] = [];
  for (const item of items) {
    try {
      await upload({ slug, entryId, file: item.file, description: item.description.trim() });
      uploaded.push(item);
    } catch (error) {
      return { uploaded, failed: item, error };
    }
  }
  return { uploaded, failed: null, error: null };
}
