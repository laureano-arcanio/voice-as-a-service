"""Textos sugeridos de la definicion del agente: el valor de los campos de comportamiento cuando faltan (None o
ausentes). Congelados: una definicion guardada sin el campo toma este texto, asi que cambiarlo cambia lo que
recibe el modelo en agentes que nadie edito. Se cambian solo con una migracion que escriba el texto viejo en
las definiciones (tests/test_suggested.py). Sin imports: lo usan models.py y app/llm/prompt.py."""

# channels.<canal>.instructions: va antes del prompt del agente en el system prompt. El de WhatsApp nombra la
# marca de las notas de voz (VOICE_NOTE_TAG de app/llm/prompt.py) escrita literal.
CHANNEL_INSTRUCTIONS = {
    "voice": "Estás en una llamada telefónica. Tu respuesta se dice en voz alta.",
    "whatsapp": ("Estás conversando por WhatsApp. Tu respuesta se manda como mensaje de texto (formato de "
                 "WhatsApp: *negrita* con un asterisco, sin otro markdown) o, si la persona mandó un audio, "
                 "como nota de voz. Los audios de la persona te llegan transcriptos y marcados "
                 "[nota de voz transcripta]. No recibís imágenes."),
    "webchat": ("Estás conversando por el chat de un sitio web. Podés dar formato con Markdown (negrita, listas, "
                "tablas y enlaces); sin imágenes ni HTML."),
}

# analysis.summary_instructions: se suma al system message del extractor si el agente pide resumen.
SUMMARY_INSTRUCTIONS = "En summary, un resumen breve de la conversación: qué quería la persona y cómo terminó."

# handoff.summary_prompt: el pedido del resumen para la persona del equipo que atiende una derivacion.
HANDOFF_SUMMARY_PROMPT = ("Resumí la llamada para la persona del equipo que la va a atender, en una sola frase de "
                          "hasta 15 palabras: quién llama (si dijo su nombre) y qué necesita.")

# turn_attention.repeat_when: cuando usar repeat_last_reply (descripcion de la herramienta).
REPEAT_WHEN = "Cuando la persona pide que repitas, dice que no escuchó o contesta con una duda"

# knowledge.when: cuando buscar en la base de conocimiento (descripcion de la herramienta search_knowledge).
KNOWLEDGE_WHEN = ("Cuando te pregunten por algo de la empresa que no está en tus instrucciones, como precios, "
                  "horarios, sucursales o requisitos")

# knowledge.media_when: cuando mandar fotos o videos de la base (descripcion de send_media).
KNOWLEDGE_MEDIA_WHEN = "Cuando la persona pida ver algo, o una foto o un video ayude a responder"

# knowledge.gaps.instructions: se suma al system del extractor con los huecos (T6).
GAPS_INSTRUCTIONS = ("En knowledge_gaps, las preguntas de la persona sobre la empresa que el agente no pudo responder "
                     "con sus instrucciones ni con la base de conocimiento (sin_respuesta), las que pasó a una persona "
                     "del equipo por no saberlas (derivada) y las que contestó una persona del equipo en la "
                     "conversación, con esa respuesta en team_answer (respondida_por_equipo). Cada pregunta escrita en "
                     "general, sin datos personales. Si no hubo, una lista vacía.")
