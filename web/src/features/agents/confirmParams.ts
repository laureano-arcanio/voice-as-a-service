import { confirmAction } from '@/components/confirm';

/** Confirmación para cambiar los parámetros de un modelo: vale para el agente y la extracción. */
export async function confirmParamsChange(): Promise<boolean> {
  return confirmAction({
    title: '¿Cambiar los parámetros del modelo?',
    message:
      'Los valores por defecto son los recomendados para este modelo. Cambiarlos puede hacer que el agente ' +
      'conteste más lento, más largo o con menos precisión. Después de guardar, probalo con una llamada o el chat.',
    confirmLabel: 'Cambiar',
  });
}
