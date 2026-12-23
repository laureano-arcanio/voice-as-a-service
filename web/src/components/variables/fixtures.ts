import type { VariableCatalog } from './catalog';

/** Catálogo mínimo con la forma de `GET /variables/catalog`, para los tests. */
export const CATALOG: VariableCatalog = {
  name_pattern: '^[a-z][a-z0-9_]{0,63}$',
  reserved: ['channel', 'today', 'now'],
  reserved_prefixes: ['call.', 'agent.', 'secrets.', 'fields.'],
  limits: { max_variables: 30, max_value_chars: 2000 },
  defaults: {
    analysis_prompt: 'Sos el extractor de datos de una llamada telefónica…',
    channel_instructions: {
      voice: 'Estás en una llamada telefónica. Tu respuesta se dice en voz alta.',
      whatsapp: 'Estás conversando por WhatsApp. …',
      webchat: 'Estás conversando por el chat de un sitio web. …',
    },
    summary_instructions: 'En summary, un resumen breve de la conversación: qué quería la persona y cómo terminó.',
    handoff_summary_prompt: 'Resumí la llamada para la persona del equipo que la va a atender, …',
    repeat_when: 'Cuando la persona pide que repitas, dice que no escuchó o contesta con una duda',
    knowledge_when:
      'Cuando te pregunten por algo de la empresa que no está en tus instrucciones, como precios, horarios o sucursales',
    knowledge_media_when: 'Cuando la persona pida ver algo, o una foto o un video ayude a responder',
    gaps_instructions:
      'En knowledge_gaps, las preguntas de la persona sobre la empresa que el agente no pudo responder.',
  },
  system: [
    {
      name: 'call.phone',
      description: 'Número de la otra punta',
      example: '+5491155550000',
      applies_to: ['prompt', 'first_message', 'tool', 'handoff'],
    },
    {
      name: 'today',
      description: 'Fecha de inicio',
      example: 'jueves 2026-11-12',
      applies_to: ['prompt', 'first_message', 'analysis', 'handoff', 'tool'],
    },
    { name: 'call.summary', description: 'Resumen del análisis', example: '…', applies_to: ['tool'] },
    { name: 'fields.<campo>', description: 'Dato del análisis', example: 'true', applies_to: ['tool'] },
    { name: 'secrets.<NOMBRE>', description: 'Secreto de la cuenta o del agente', example: 'CRM_TOKEN', applies_to: ['tool'] },
    { name: 'area', description: 'Área a la que se deriva', example: 'Ventas', applies_to: ['handoff'] },
    { name: 'persona', description: 'Persona que atiende', example: 'Ana', applies_to: ['handoff'] },
    { name: 'resumen', description: 'Motivo de la derivación', example: '…', applies_to: ['handoff'] },
  ],
  protocol: [
    {
      key: 'voice_note_tag',
      label: 'Marca de los audios de la persona (va antes del texto transcripto)',
      text: '[nota de voz transcripta]',
      channels: ['whatsapp'],
    },
  ],
};

export const DECLARED = [
  { name: 'nombre', description: 'Nombre del cliente' },
  { name: 'deuda', description: '' },
];
