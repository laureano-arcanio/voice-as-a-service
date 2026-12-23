import { describe, expect, it } from 'vitest';
import {
  blankStage,
  errorTarget,
  EXTERNAL_DEFAULTS,
  fromDraft,
  hasAnalysis,
  keepKeys,
  MAX_ANALYSIS_PROMPT,
  move,
  newField,
  newVariable,
  pathLabel,
  renameField,
  stableJson,
  toDraft,
  TURN_ATTENTION_DEFAULTS,
  variableNameError,
  withPhoneField,
} from './draft';

// Como la devuelve el servidor (model_dump con exclude_none), con lo que maneja el editor.
const def = {
  id: 'demo',
  version: 3,
  agent: { name: 'Sofía', language: 'es-AR', voice: 'sofia' },
  prompt: '# Identidad\nSos Sofía.\n\n# Objetivo\nAgendar una demo con {{nombre}}.\n',
  first_message: 'Hola, ¿hablo con {{nombre}}?',
  first_message_audio: true,
  first_message_delay_ms: 300,
  variables: [
    { name: 'nombre', default: 'Ana', description: 'Nombre de la persona' },
    { name: 'deuda', default: '1000', description: '' },
  ],
  analysis: {
    summary: true,
    instructions: 'Extraé lo que la persona dijo.',
    fields: [
      { name: 'wants', label: 'Quiere', description: 'Quiere una demo', type: 'boolean' },
      { name: 'zone', description: 'Zona', type: 'choice', options: ['norte', 'sur'] },
    ],
  },
  record_audio: true,
};

describe('toDraft / fromDraft', () => {
  it('ida y vuelta con prompt, variables y análisis', () => {
    expect(stableJson(fromDraft(toDraft(def)))).toBe(stableJson(def));
    const d = toDraft(def);
    expect(d.prompt).toContain('# Objetivo');
    expect(d.variables.map((v) => [v.name, v.default])).toEqual([
      ['nombre', 'Ana'],
      ['deuda', '1000'],
    ]);
    expect(d.analysis.fields.map((f) => f.name)).toEqual(['wants', 'zone']);
  });

  it('el orden de los datos y las variables es el de la definición (listas)', () => {
    const d = toDraft({
      ...def,
      variables: [
        { name: 'zeta', default: '', description: '' },
        { name: 'alfa', default: '', description: '' },
      ],
      analysis: {
        ...def.analysis,
        fields: [
          { name: 'z', description: 'z', type: 'string' },
          { name: 'a', description: 'a', type: 'string' },
          { name: 'm', description: 'm', type: 'string' },
        ],
      },
    });
    expect(d.variables.map((v) => v.name)).toEqual(['zeta', 'alfa']);
    expect(d.analysis.fields.map((f) => f.name)).toEqual(['z', 'a', 'm']);
    const out = fromDraft(d) as { analysis: { fields: { name: string }[] } };
    expect(out.analysis.fields.map((f) => f.name)).toEqual(['z', 'a', 'm']);
  });

  it('sin datos ni prompt no va analysis', () => {
    const d = toDraft({ ...def, analysis: undefined });
    expect(d.analysis).toEqual({
      summary: true,
      prompt: '',
      legacyInstructions: '',
      summaryInstructions: null,
      llm: null,
      fields: [],
    });
    expect(hasAnalysis(d.analysis)).toBe(false);
    expect(fromDraft(d)).not.toHaveProperty('analysis');
    expect(fromDraft({ ...d, analysis: { ...d.analysis, summary: false } })).not.toHaveProperty('analysis');
    // Con un dato, sí, con su resumen.
    expect(fromDraft(withPhoneField(d))).toMatchObject({ analysis: { summary: true } });
  });

  it('analysis.prompt: ida y vuelta; con prompt no van las instrucciones viejas', () => {
    const withPrompt = {
      ...def,
      analysis: { summary: true, prompt: 'Sos el extractor de {{today}}. Extraé el mail.', fields: def.analysis.fields },
    };
    const d = toDraft(withPrompt);
    expect(d.analysis.prompt).toBe('Sos el extractor de {{today}}. Extraé el mail.');
    expect(d.analysis.legacyInstructions).toBe('');
    expect(MAX_ANALYSIS_PROMPT).toBe(20_000);
    expect(stableJson(fromDraft(toDraft(withPrompt)))).toBe(stableJson(withPrompt));
    // Con el prompt lleno, `instructions` no viaja: es la migración de lo deprecado.
    expect(fromDraft(d).analysis).not.toHaveProperty('instructions');
    // La forma que devuelve el servidor (model_dump: prompt '' explícito) canónica igual: sin cambios fantasma.
    const server = { ...def, analysis: { ...def.analysis, prompt: '' } };
    expect(stableJson(fromDraft(toDraft(server)))).toBe(stableJson(def));
  });

  it('instructions viejas: guardar sin tocar el prompt no las pierde; traerlas migra', () => {
    // def.analysis tiene instructions y no prompt: tal cual se guarda, tal cual vuelve.
    expect(stableJson(fromDraft(toDraft(def)))).toBe(stableJson(def));
    const d = toDraft(def);
    const out = fromDraft(d) as { analysis: Record<string, unknown> };
    expect(out.analysis.instructions).toBe('Extraé lo que la persona dijo.');
    expect(out.analysis).not.toHaveProperty('prompt');
    // "Traer al prompt": compone default + INSTRUCCIONES + legacy; al guardar, ya no van.
    const brought = {
      ...d,
      analysis: {
        ...d.analysis,
        prompt: `DEFAULT\n\nINSTRUCCIONES:\n${d.analysis.legacyInstructions}`,
      },
    };
    const migrated = fromDraft(brought) as { analysis: Record<string, unknown> };
    expect(migrated.analysis.prompt).toContain('INSTRUCCIONES:\nExtraé lo que la persona dijo.');
    expect(migrated.analysis).not.toHaveProperty('instructions');
  });

  it('hasAnalysis: solo el prompt ya alcanza (los espacios no)', () => {
    const d = toDraft({ ...def, analysis: { summary: true, prompt: 'Extraé el mail.', fields: [] } });
    expect(hasAnalysis(d.analysis)).toBe(true);
    expect(fromDraft(d).analysis).toMatchObject({ prompt: 'Extraé el mail.', fields: [] });
    const blank = toDraft({ ...def, analysis: { summary: true, prompt: '  ', fields: [] } });
    expect(hasAnalysis(blank.analysis)).toBe(false);
    expect(fromDraft(blank)).not.toHaveProperty('analysis');
    // Las instrucciones viejas solas también cuentan (no se borra el análisis al editar).
    expect(hasAnalysis(toDraft(def).analysis)).toBe(true);
  });

  it('una variable a medio completar (sin nombre) no se guarda', () => {
    const d = toDraft(def);
    d.variables.push({ ...newVariable(d.variables), name: '  ' });
    const out = fromDraft(d) as { variables: { name: string }[] };
    expect(out.variables.map((v) => v.name)).toEqual(['nombre', 'deuda']);
  });

  it('record_audio: false no va (como la voz); true si', () => {
    expect(toDraft({ ...def, record_audio: false }).recordAudio).toBe(false);
    expect(fromDraft(toDraft({ ...def, record_audio: false }))).not.toHaveProperty('record_audio');
    expect(fromDraft(toDraft(def))).toMatchObject({ record_audio: true });
  });

  it('un tipo de dato que la UI no conoce se conserva (no pasa a string)', () => {
    const d = {
      ...def,
      analysis: {
        ...def.analysis,
        fields: [{ name: 'x', description: 'x', type: 'tipo_nuevo' }],
      },
    };
    expect(fromDraft(toDraft(d)).analysis).toMatchObject({ fields: [{ type: 'tipo_nuevo' }] });
  });

  it('withPhoneField: agrega telefono (tipo phone) al análisis si falta; no lo duplica', () => {
    const d = withPhoneField(toDraft(def));
    const phone = d.analysis.fields.at(-1)!;
    expect(phone).toMatchObject({ name: 'telefono', type: 'phone', label: 'Teléfono' });
    expect(withPhoneField(d).analysis.fields).toHaveLength(d.analysis.fields.length);
    const fields = (fromDraft(d) as { analysis: { fields: object[] } }).analysis.fields;
    expect(fields.at(-1)).toMatchObject({ name: 'telefono', type: 'phone' });
  });

  it('wa_session_minutes: sin valor no va (como record_audio); con valor, ida y vuelta', () => {
    expect(toDraft(def).waSessionMinutes).toBeNull();
    expect(fromDraft(toDraft(def))).not.toHaveProperty('wa_session_minutes');
    const d = toDraft({ ...def, wa_session_minutes: 2 });
    expect(d.waSessionMinutes).toBe(2);
    expect(fromDraft(d)).toMatchObject({ wa_session_minutes: 2 });
  });

  it('llm (conexiones BYOK): ida y vuelta, y sin etapas externas no va a la definición', () => {
    const llm = {
      stages: [
        { from_turn: 1 },
        {
          from_turn: 4,
          connection: 'c1',
          model: 'vendor/model',
          generation: { params: { temperature: 0.3, top_p: 0.9 } },
        },
      ],
      fallback_local: false,
    };
    const d = toDraft({ ...def, llm });
    expect(
      d.llm?.stages.map((s) => [
        s.fromTurn,
        s.connection,
        s.model,
        s.generation.map((p) => [p.name, p.value]),
      ]),
    ).toEqual([
      [1, null, '', []],
      [
        4,
        'c1',
        'vendor/model',
        [
          ['temperature', 0.3],
          ['top_p', 0.9],
        ],
      ],
    ]);
    expect(fromDraft(d)).toMatchObject({ llm });
    expect(fromDraft(toDraft(def))).not.toHaveProperty('llm');
    const local = toDraft({ ...def, llm: { stages: [{ from_turn: 1 }], fallback_local: true } });
    expect(fromDraft(local)).not.toHaveProperty('llm');
    // Una etapa local con parametros si viaja (no necesita conexion).
    local.llm!.stages[0]!.generation = [{ key: 'k', name: 'temperature', value: 0.5 }];
    expect(fromDraft(local)).toMatchObject({
      llm: { stages: [{ from_turn: 1, generation: { params: { temperature: 0.5 } } }], fallback_local: true },
    });
  });

  it('una etapa con un modelo de Atentina: ida y vuelta del slug sin conexión', () => {
    const llm = {
      stages: [
        { from_turn: 1, model: 'glm-5.3-flash' },
        { from_turn: 4, generation: { params: { temperature: 0.3 } } },
      ],
      fallback_local: true,
    };
    const d = toDraft({ ...def, llm });
    expect(d.llm?.stages.map((s) => [s.connection, s.model])).toEqual([
      [null, 'glm-5.3-flash'],
      [null, ''],
    ]);
    expect(stableJson(fromDraft(d))).toBe(stableJson({ ...def, llm }));
    // El default de Atentina (sin slug) no viaja si no hay nada más.
    expect(
      fromDraft(toDraft({ ...def, llm: { stages: [{ from_turn: 1 }], fallback_local: true } })),
    ).not.toHaveProperty('llm');
  });

  it('analysis.llm: ida y vuelta del modelo de la extracción y de su generación', () => {
    const withLlm = {
      ...def,
      analysis: {
        ...def.analysis,
        llm: { model: 'glm-5.3-flash', generation: { params: { max_tokens: 256 } } },
      },
    };
    const d = toDraft(withLlm);
    expect(d.analysis.llm).toMatchObject({ connection: null, model: 'glm-5.3-flash' });
    expect(stableJson(fromDraft(d))).toBe(stableJson(withLlm));
    // Una conexión lleva su modelo del proveedor.
    const byok = {
      ...def,
      analysis: { ...def.analysis, llm: { connection: 'c1', model: 'vendor/model' } },
    };
    expect(stableJson(fromDraft(toDraft(byok)))).toBe(stableJson(byok));
    // Elegir el default de Atentina a propósito se conserva (es distinto de "el de la conversación").
    const implicit = toDraft({ ...def, analysis: { ...def.analysis, llm: {} } });
    expect(implicit.analysis.llm).toEqual({ connection: null, model: '', generation: [] });
    expect(fromDraft(implicit).analysis).toMatchObject({ llm: {} });
    // Sin el bloque, el de la conversación.
    expect(toDraft(def).analysis.llm).toBeNull();
  });

  it('hasAnalysis: elegir el modelo de la extracción ya pide el análisis', () => {
    const d = toDraft({
      ...def,
      analysis: { summary: true, llm: { model: 'glm-5.3-flash' }, fields: [] },
    });
    expect(hasAnalysis(d.analysis)).toBe(true);
    expect(fromDraft(d).analysis).toMatchObject({ llm: { model: 'glm-5.3-flash' } });
  });

  it('generation del agente: ida y vuelta con tipos y sin parametros no va', () => {
    const d = toDraft({ ...def, generation: { params: { temperature: 0.4, enable_thinking: true } } });
    expect(d.generation.map((p) => [p.name, p.value])).toEqual([
      ['temperature', 0.4],
      ['enable_thinking', true],
    ]);
    expect(fromDraft(d)).toMatchObject({
      generation: { params: { temperature: 0.4, enable_thinking: true } },
    });
    expect(fromDraft(toDraft(def))).not.toHaveProperty('generation');
  });

  it('los errores de llm llevan a la sección Modelo de lenguaje', () => {
    const d = toDraft(def);
    expect(errorTarget(d, 'llm.stages.1.connection')).toEqual({ section: 'modelo' });
    expect(errorTarget(d, 'generation.params.temperature')).toEqual({ section: 'modelo' });
    expect(pathLabel(d, 'llm.stages.1.connection')).toBe('Modelo de lenguaje › etapa 2 › conexión');
  });

  it('sin voz, sin etiqueta y sin opciones fuera de choice: no van', () => {
    const d = toDraft(def);
    d.voice = '';
    d.analysis.fields[1] = { ...d.analysis.fields[1]!, type: 'string', label: '' };
    const out = fromDraft(d) as { agent: object; analysis: { fields: Record<string, unknown>[] } };
    expect(out.agent).not.toHaveProperty('voice');
    expect(out.analysis.fields[1]).not.toHaveProperty('options');
    expect(out.analysis.fields[1]).not.toHaveProperty('label');
  });

  it('el último dato conserva su orden al guardar', () => {
    const d = toDraft(def);
    const out = fromDraft(d) as { analysis: { fields: { name: string }[] } };
    expect(out.analysis.fields.map((f) => f.name)).toEqual(['wants', 'zone']);
  });
});

describe('edición', () => {
  it('renombrar un dato le cambia el nombre interno', () => {
    const d = renameField(toDraft(def), 0, 'quiere');
    expect(d.analysis.fields[0]!.name).toBe('quiere');
  });

  it('mover y datos nuevos', () => {
    const d = toDraft(def);
    expect(move(d.analysis.fields, 1, 0).map((f) => f.name)).toEqual(['zone', 'wants']);
    expect(move(d.analysis.fields, 0, -1)).toBe(d.analysis.fields);
    expect(newField(d.analysis.fields).name).toBe('dato_3');
    expect(newVariable(d.variables).name).toBe('variable_3');
  });

  it('conserva las claves de las filas al recargar la guardada', () => {
    const d = toDraft(def);
    const fresh = toDraft(def);
    const next = keepKeys(d, fresh);
    expect(next.analysis.fields.map((f) => f.key)).toEqual(d.analysis.fields.map((f) => f.key));
    expect(next.variables.map((v) => v.key)).toEqual(d.variables.map((v) => v.key));
  });
});

describe('variables', () => {
  const catalog = {
    name_pattern: '^[a-z][a-z0-9_]{0,63}$',
    reserved: ['channel', 'today', 'now'],
    reserved_prefixes: ['call.', 'agent.', 'secrets.', 'fields.'],
  };

  it('valida el nombre como el backend', () => {
    expect(variableNameError('deuda', catalog, [])).toBeNull();
    expect(variableNameError('Deuda-1', catalog, [])).toMatch(/Minúsculas/);
    expect(variableNameError('today', catalog, [])).toMatch(/sistema/);
    expect(variableNameError('call.phone', catalog, [])).toMatch(/sistema/);
    expect(variableNameError('secrets.X', catalog, [])).toMatch(/sistema/);
    expect(variableNameError('deuda', catalog, ['deuda', 'otra'], 0)).toBeNull();
    expect(variableNameError('deuda', catalog, ['otra', 'deuda'], 0)).toBe('Repetida.');
    expect(variableNameError('', catalog, [])).toBe('Ponele un nombre.');
  });
});

describe('errores', () => {
  it('ubica la ruta en el formulario y la traduce', () => {
    const d = toDraft(def);
    expect(errorTarget(d, 'prompt')).toEqual({ section: 'prompt' });
    expect(errorTarget(d, 'first_message')).toEqual({ section: 'primer_mensaje' });
    expect(errorTarget(d, 'first_message_delay_ms')).toEqual({ section: 'primer_mensaje' });
    expect(errorTarget(d, 'variables.1.name')).toEqual({ section: 'variable', key: d.variables[1]!.key });
    expect(errorTarget(d, 'variables')).toEqual({ section: 'variables' });
    expect(errorTarget(d, 'analysis.instructions')).toEqual({ section: 'analisis' });
    expect(errorTarget(d, 'analysis.prompt')).toEqual({ section: 'analisis' });
    expect(errorTarget(d, 'analysis.llm.model')).toEqual({ section: 'analisis' });
    expect(pathLabel(d, 'analysis.llm.model')).toBe('Análisis al terminar › Modelo de la extracción › modelo');
    expect(errorTarget(d, 'analysis.fields.1.description')).toEqual({
      section: 'dato',
      key: d.analysis.fields[1]!.key,
    });
    // Una definicion vieja con resultados: la ruta cae en la seccion del análisis.
    expect(errorTarget(d, 'analysis.outcomes.0.when')).toEqual({ section: 'analisis' });
    expect(errorTarget(d, 'agent.voice')).toEqual({ section: 'voz' });
    expect(errorTarget(d, '')).toBeNull();
    expect(pathLabel(d, 'prompt')).toBe('Prompt');
    expect(pathLabel(d, 'analysis.fields.1.description')).toBe(
      'Análisis al terminar › Datos › zone › descripción',
    );
    expect(pathLabel(d, 'variables.0.name')).toBe('Variables › nombre › nombre');
  });
});

describe('herramientas del cliente', () => {
  const withTools = {
    ...def,
    tools: [{ tool: 'consultar_turnos' }, { tool: 'reservar' }],
    tool_settings: { max_calls_per_turn: 2, limit_message: 'No pude.' },
  };

  it('ida y vuelta de {tool} y tool_settings; nunca manda engine', () => {
    const d = toDraft(withTools);
    expect(d.clientTools.map((g) => g.tool)).toEqual(['consultar_turnos', 'reservar']);
    expect(d.maxToolCallsPerTurn).toBe(2);
    expect(d.toolLimitMessage).toBe('No pude.');
    const out = fromDraft(d);
    expect(stableJson(out)).toBe(stableJson(withTools));
    expect(out).not.toHaveProperty('engine');
  });

  it('una definición vieja (engine, apps, confirm por agente) se lee sin eso', () => {
    const d = toDraft({
      ...def,
      engine: 'assistant',
      tools: [
        { app: 'gestion', tools: ['*'] },
        { tool: 'reservar', confirm: true },
      ],
    });
    const out = fromDraft(d);
    expect(out.tools).toEqual([{ tool: 'reservar' }]);
    expect(out).not.toHaveProperty('engine');
  });

  it('con tu propio agente no manda tools ni tool_settings', () => {
    const d = toDraft(withTools);
    const ext = fromDraft({ ...d, external: { connection: 'c1', ...EXTERNAL_DEFAULTS } });
    expect(ext).not.toHaveProperty('tools');
    expect(ext).not.toHaveProperty('tool_settings');
  });

  it('el error tools.N.tool nombra la herramienta', () => {
    const d = toDraft(withTools);
    expect(errorTarget(d, 'tools.1.tool')).toEqual({ section: 'herramientas' });
    expect(pathLabel(d, 'tools.1.tool')).toBe('Herramientas › reservar › herramienta');
    expect(errorTarget(d, 'tool_settings.limit_message')).toEqual({ section: 'herramientas' });
    expect(pathLabel(d, 'tool_settings.limit_message')).toBe('Herramientas › mensaje al llegar al tope');
  });
});

describe('tu propio agente (external)', () => {
  const ext = {
    ...def,
    external: {
      connection: 'c1',
      model: 'ventas',
      first_token_timeout_ms: 3000,
      error_message: 'Perdón, ¿me repetís?',
      max_errors: 3,
      on_errors: 'transfer:a1',
    },
    handoff: {
      areas: [{ area_id: 'a1', when: '' }],
      hold_music: { enabled: true, track: 'default', volume: 0.3 },
    },
  };

  it('ida y vuelta conserva la configuración y la derivación', () => {
    expect(stableJson(fromDraft(toDraft(ext as never)))).toBe(stableJson(ext));
  });

  it('sin modelo ni prompt no los manda; los defaults si', () => {
    const d = toDraft({ ...def, external: { connection: 'c1' } } as never);
    expect(fromDraft(d).external).toEqual({
      connection: 'c1',
      first_token_timeout_ms: 4000,
      error_message: 'Disculpá, se me cortó. ¿Me lo repetís?',
      max_errors: 2,
      on_errors: 'hang_up',
    });
  });

  it('apagado no manda external; con external no manda llm ni generation', () => {
    const d = toDraft(ext as never);
    expect(fromDraft({ ...d, external: null }).external).toBeUndefined();
    const withLlm = toDraft({ ...ext, generation: { params: { temperature: 0.2 } } } as never);
    expect(fromDraft(withLlm).generation).toBeUndefined();
  });

  it('el resumen por email no agrega un dato de teléfono', () => {
    const d = toDraft({ ...ext, analysis: { summary: true, fields: [] } } as never);
    expect(withPhoneField(d).analysis.fields).toHaveLength(0);
  });

  it('los errores de external van a la sección Tu propio agente', () => {
    const d = toDraft(ext as never);
    expect(errorTarget(d, 'external.connection')).toEqual({ section: 'externo' });
    expect(pathLabel(d, 'external.on_errors')).toBe('Tu propio agente › después de los errores');
  });
});

describe('turn_attention (si la persona no responde)', () => {
  // Como lo guarda el servidor: el bloque completo, con los defaults llenos.
  const block = {
    enabled: true,
    reminder_after_ms: 7000,
    reminder_max: 2,
    reminder_gap_ms: 7000,
    end_after_ms: 30000,
    stt_retry: true,
    transcription_timeout_ms: 3000,
    repeat_last_reply: true,
    reminder_text: '',
    end_text: '',
    on_end: 'hang_up',
    on_end_area_id: '',
  };

  it('ida y vuelta con el bloque activo y con valores custom (ms ↔ segundos)', () => {
    const on = { ...def, turn_attention: { ...block } };
    expect(stableJson(fromDraft(toDraft(on)))).toBe(stableJson(on));
    const custom = {
      ...def,
      turn_attention: {
        ...block,
        reminder_after_ms: 5000,
        reminder_max: 3,
        // 3333 ms = 3,333 s: al volver tiene que dar exacto.
        reminder_gap_ms: 3333,
        end_after_ms: 45000,
        stt_retry: false,
        transcription_timeout_ms: 2000,
        repeat_last_reply: false,
        reminder_text: '¿Me escuchás bien?',
        end_text: 'Chau, gracias',
        on_end: 'transfer',
        on_end_area_id: 'a1',
      },
    };
    const d = toDraft(custom);
    expect(d.turnAttention).toMatchObject({
      reminderAfterS: 5,
      reminderMax: 3,
      reminderGapS: 3.333,
      endAfterS: 45,
      transcriptionTimeoutS: 2,
      onEnd: 'transfer',
      onEndAreaId: 'a1',
    });
    expect(stableJson(fromDraft(d))).toBe(stableJson(custom));
  });

  it('sin bloque no se escribe: una definición vieja queda igual', () => {
    expect(toDraft(def).turnAttention).toEqual({ enabled: false, ...TURN_ATTENTION_DEFAULTS });
    expect(fromDraft(toDraft(def))).not.toHaveProperty('turn_attention');
    expect(stableJson(fromDraft(toDraft(def)))).toBe(stableJson(def));
  });

  it('bloque apagado con los defaults no se escribe', () => {
    const off = { ...def, turn_attention: { ...block, enabled: false } };
    expect(toDraft(off).turnAttention.enabled).toBe(false);
    expect(fromDraft(toDraft(off))).not.toHaveProperty('turn_attention');
  });

  it('apagado con un valor custom se escribe con enabled: false', () => {
    const off = { ...def, turn_attention: { ...block, enabled: false, end_after_ms: 60000 } };
    const out = fromDraft(toDraft(off)) as { turn_attention: Record<string, unknown> };
    expect(out.turn_attention).toMatchObject({ enabled: false, end_after_ms: 60000 });
  });

  it('un bloque parcial se completa con los defaults (como lo normaliza el servidor)', () => {
    const d = toDraft({ ...def, turn_attention: { enabled: true } });
    expect(d.turnAttention).toMatchObject({ enabled: true, reminderAfterS: 7, endAfterS: 30 });
    expect(fromDraft(d).turn_attention).toMatchObject({
      enabled: true,
      reminder_after_ms: 7000,
      end_after_ms: 30000,
    });
  });

  it('los errores de turn_attention llevan a su sección y se nombran como en el formulario', () => {
    const d = toDraft(def);
    expect(errorTarget(d, 'turn_attention.end_after_ms')).toEqual({ section: 'sin_respuesta' });
    expect(errorTarget(d, 'turn_attention.on_end')).toEqual({ section: 'sin_respuesta' });
    expect(errorTarget(d, 'turn_attention.on_end_area_id')).toEqual({ section: 'sin_respuesta' });
    expect(pathLabel(d, 'turn_attention.end_after_ms')).toBe(
      'Si la persona no responde › cerrar la llamada a los',
    );
    expect(pathLabel(d, 'turn_attention.on_end_area_id')).toBe('Si la persona no responde › área al cerrar');
  });
});

describe('llm: proveedores de OpenRouter por etapa', () => {
  const llm = {
    stages: [
      {
        from_turn: 1,
        connection: 'c1',
        model: 'deepseek/deepseek-v4.1-flash-1017',
        provider: { only: ['nebius/fp4', 'baseten'], allow_fallbacks: false, require_parameters: true },
      },
      // Sin tags: el servidor lo normaliza a null, así que no viaja de vuelta.
      { from_turn: 4, connection: 'c1', model: 'vendor/model', provider: { only: [] } },
    ],
    fallback_local: false,
  };

  it('ida y vuelta: se lee con defaults y se escribe tal cual (solo con tags)', () => {
    const d = toDraft({ ...def, llm });
    expect(d.llm?.stages[0]!.provider).toEqual({
      only: ['nebius/fp4', 'baseten'],
      allowFallbacks: false,
      requireParameters: true,
    });
    expect(d.llm?.stages[1]!.provider).toEqual({ only: [], allowFallbacks: true, requireParameters: true });
    const out = fromDraft(d) as { llm: { stages: Record<string, unknown>[] } };
    expect(out.llm.stages[0]).toMatchObject({ provider: llm.stages[0]!.provider });
    // Sin tags no viaja: el servidor lo normaliza a null.
    expect(out.llm.stages[1]).not.toHaveProperty('provider');
    const round = {
      ...def,
      llm: { ...llm, stages: [llm.stages[0]!, { from_turn: 4, connection: 'c1', model: 'vendor/model' }] },
    };
    expect(stableJson(fromDraft(d))).toBe(stableJson(round));
  });

  it('una definición vieja sin provider se lee con los defaults y no lo escribe', () => {
    const old = {
      stages: [{ from_turn: 1 }, { from_turn: 4, connection: 'c1', model: 'vendor/model' }],
      fallback_local: true,
    };
    const d = toDraft({ ...def, llm: old });
    expect(d.llm?.stages.every((st) => st.provider.only.length === 0)).toBe(true);
    const out = fromDraft(d) as { llm?: { stages: Record<string, unknown>[] } };
    expect(out.llm?.stages.every((st) => !('provider' in st))).toBe(true);
    expect(stableJson(fromDraft(d))).toBe(stableJson({ ...def, llm: old }));
  });

  it('una etapa local con tags de provider viaja: descartarlos perdería lo escrito', () => {
    const d = toDraft({ ...def, llm: { stages: [{ from_turn: 1 }], fallback_local: true } });
    expect(fromDraft(d)).not.toHaveProperty('llm');
    d.llm!.stages[0]!.provider.only = ['baseten'];
    const out = fromDraft(d) as { llm: { stages: Record<string, unknown>[] } };
    expect(out.llm.stages[0]).toMatchObject({ provider: { only: ['baseten'] } });
  });

  it('blankStage trae el provider vacío con los defaults', () => {
    expect(blankStage(1).provider).toEqual({ only: [], allowFallbacks: true, requireParameters: true });
  });

  it('los errores de provider llevan a Modelo de lenguaje y se nombran como en el formulario', () => {
    const d = toDraft(def);
    expect(errorTarget(d, 'llm.stages.1.provider')).toEqual({ section: 'modelo' });
    expect(pathLabel(d, 'llm.stages.1.provider')).toBe(
      'Modelo de lenguaje › etapa 2 › proveedores de OpenRouter',
    );
    expect(pathLabel(d, 'llm.stages.1.provider.only')).toBe(
      'Modelo de lenguaje › etapa 2 › proveedores de OpenRouter › proveedores elegidos',
    );
  });
});

type Rec = Record<string, Record<string, unknown>>;

describe('textos sugeridos de la definición (null = ausente)', () => {
  const full = {
    ...def,
    channels: {
      voice: { instructions: 'Llamada.' },
      whatsapp: { instructions: '' },
      webchat: { instructions: 'Chat.' },
    },
    analysis: { ...def.analysis, summary_instructions: 'Resumí.' },
    handoff: {
      areas: [{ area_id: 'a1', when: '' }],
      summary_prompt: 'Resumí para el equipo.',
      hold_music: { enabled: true, track: 'default', volume: 0.3 },
    },
    turn_attention: { enabled: true, repeat_when: 'Si no escuchó' },
  };

  it('una definición vieja no cambia al pasar por el formulario (no marca cambios)', () => {
    const d = toDraft(def);
    expect(d.channels).toEqual({ voice: null, whatsapp: null, webchat: null });
    expect(d.analysis.summaryInstructions).toBeNull();
    expect(d.handoff.summaryPrompt).toBeNull();
    expect(d.turnAttention.repeatWhen).toBeNull();
    const out = fromDraft(d);
    expect(stableJson(out)).toBe(stableJson(def));
    expect(out).not.toHaveProperty('channels');
  });

  it('ida y vuelta con los textos escritos; "" se guarda', () => {
    const d = toDraft(full);
    expect(d.channels).toEqual({ voice: 'Llamada.', whatsapp: '', webchat: 'Chat.' });
    const out = fromDraft(d) as Rec;
    expect(out.channels).toEqual(full.channels);
    expect(out.analysis.summary_instructions).toBe('Resumí.');
    expect(out.handoff.summary_prompt).toBe('Resumí para el equipo.');
    expect(out.turn_attention.repeat_when).toBe('Si no escuchó');
  });

  it('un canal sin texto no viaja y con tu propio agente no se manda ninguno', () => {
    const d = toDraft(full);
    const one = fromDraft({ ...d, channels: { voice: null, whatsapp: '', webchat: null } }) as Rec;
    expect(one.channels).toEqual({ whatsapp: { instructions: '' } });
    const ext = fromDraft({ ...d, external: { ...EXTERNAL_DEFAULTS } as never });
    expect(ext).not.toHaveProperty('channels');
  });

  it('null en handoff y turn_attention cuenta como default: no crea el bloque', () => {
    expect(fromDraft(toDraft(def))).not.toHaveProperty('handoff');
    expect(fromDraft(toDraft(def))).not.toHaveProperty('turn_attention');
    const d = toDraft(def);
    const out = fromDraft({ ...d, handoff: { ...d.handoff, summaryPrompt: 'x' } });
    expect(out).not.toHaveProperty('handoff');
    const t = fromDraft({ ...d, turnAttention: { ...d.turnAttention, repeatWhen: 'x' } });
    expect(t).toHaveProperty('turn_attention');
  });

  it('un bloque presente sin el texto no lo agrega', () => {
    const h = { areas: [{ area_id: 'a1', when: '' }], hold_music: { enabled: true, track: 'default', volume: 0.3 } };
    const out = fromDraft(toDraft({ ...def, handoff: h })) as Rec;
    expect(out.handoff).toEqual(h);
  });

  it('los errores de cada ruta llevan a su sección', () => {
    const d = toDraft(full);
    expect(errorTarget(d, 'channels.whatsapp.instructions')).toEqual({ section: 'canales' });
    expect(errorTarget(d, 'analysis.summary_instructions')).toEqual({ section: 'analisis' });
    expect(errorTarget(d, 'handoff.summary_prompt')).toEqual({ section: 'derivacion' });
    expect(errorTarget(d, 'turn_attention.repeat_when')).toEqual({ section: 'sin_respuesta' });
    expect(pathLabel(d, 'channels.whatsapp.instructions')).toBe('Canales › WhatsApp › instrucciones');
  });
});

describe('base de conocimiento (knowledge)', () => {
  const knowledge = {
    bases: ['precios', 'horarios'],
    when: 'Cuando pregunten algo de la empresa.',
    media_when: 'Cuando pidan fotos o videos.',
    max_results: 5,
    gaps: { enabled: true, base: 'horarios', instructions: 'Anotá los huecos.' },
  };

  it('sin knowledge el borrador arranca vacío y no agrega el bloque', () => {
    const d = toDraft(def);
    expect(d.knowledge).toEqual({
      bases: [],
      when: null,
      mediaWhen: null,
      maxResults: 3,
      gaps: { enabled: false, base: null, instructions: null },
    });
    expect(fromDraft(d)).not.toHaveProperty('knowledge');
  });

  it('ida y vuelta con el bloque completo; lo ausente no viaja', () => {
    expect(fromDraft(toDraft({ ...def, knowledge }))).toMatchObject({ knowledge });
    const d = toDraft({ ...def, knowledge: { bases: ['precios'] } });
    expect(d.knowledge).toEqual({
      bases: ['precios'],
      when: null,
      mediaWhen: null,
      maxResults: 3,
      gaps: { enabled: false, base: null, instructions: null },
    });
    const out = fromDraft(d) as { knowledge: Record<string, unknown> & { gaps: Record<string, unknown> } };
    expect(out.knowledge).toMatchObject({
      bases: ['precios'],
      max_results: 3,
      gaps: { enabled: false },
    });
    expect(out.knowledge).not.toHaveProperty('when');
    expect(out.knowledge).not.toHaveProperty('media_when');
    expect(out.knowledge.gaps).not.toHaveProperty('base');
    expect(out.knowledge.gaps).not.toHaveProperty('instructions');
  });

  it('sin bases no va y con tu propio agente tampoco', () => {
    const d = toDraft({ ...def, knowledge });
    expect(fromDraft({ ...d, knowledge: { ...d.knowledge, bases: [] } })).not.toHaveProperty('knowledge');
    expect(fromDraft({ ...d, external: { ...EXTERNAL_DEFAULTS } as never })).not.toHaveProperty(
      'knowledge',
    );
  });

  it('los errores de knowledge llevan a Conocimiento con su nombre', () => {
    const d = toDraft({ ...def, knowledge });
    expect(errorTarget(d, 'knowledge.bases.0')).toEqual({ section: 'conocimiento' });
    expect(errorTarget(d, 'knowledge.gaps.instructions')).toEqual({ section: 'conocimiento' });
    expect(pathLabel(d, 'knowledge.bases.0')).toBe('Conocimiento › bases › precios');
    expect(pathLabel(d, 'knowledge.bases.1')).toBe('Conocimiento › bases › horarios');
    expect(pathLabel(d, 'knowledge.when')).toBe('Conocimiento › cuándo buscar');
    expect(pathLabel(d, 'knowledge.media_when')).toBe(
      'Conocimiento › cuándo mandar fotos y videos',
    );
    expect(pathLabel(d, 'knowledge.max_results')).toBe('Conocimiento › resultados por búsqueda');
    expect(pathLabel(d, 'knowledge.gaps.base')).toBe('Conocimiento › Huecos › base sugerida');
    expect(pathLabel(d, 'knowledge.gaps.instructions')).toBe(
      'Conocimiento › Huecos › instrucciones de los huecos',
    );
  });
});
