"""Prompts del motor: la definicion del agente y el protocolo de la plataforma, nada mas.

Sin reglas de comportamiento (como preguntar, cuando cortar, como decir los numeros): esas son reglas del agente,
en su definicion, a la vista y editables (AGENTS.md, "Reglas de desarrollo"). El texto para la voz lo
normaliza la plataforma antes del TTS (app/voice/speech_text.py); terminar y derivar son herramientas
(app/llm/platform_tools.py)."""
import json

import yaml

from app.conversation import variables
from app.conversation.models import WEB_CHAT_CHANNEL, ConversationState, Message, Workflow

DEFAULT_ANALYSIS_PROMPT = """Sos el extractor de datos de {where}. No hablás con nadie: leés la conversación entre el agente y el usuario y devolvés, para cada campo, el valor que dio el usuario, o null si no lo dio. Cada campo con su tipo y su descripción. KNOWN FIELDS son los datos ya guardados."""
# Se suma si el agente pide resumen (analysis.summary).
SUMMARY_PROMPT = " En summary, un resumen breve de la conversación: qué quería la persona y cómo terminó."

# Marca de los mensajes del usuario que llegaron como audio (WhatsApp): son una transcripcion.
VOICE_NOTE_TAG = "[nota de voz transcripta]"

# El canal sale de la conversacion (state.channel), no del agente: la misma definicion atiende llamadas y
# WhatsApp. Lo que cambia es el formato del medio.
CHANNEL = {
    "voice": "Estás en una llamada telefónica. Tu respuesta se dice en voz alta.",
    "whatsapp": ("Estás conversando por WhatsApp. Tu respuesta se manda como mensaje de texto (formato de "
                 "WhatsApp: *negrita* con un asterisco, sin otro markdown) o, si la persona mandó un audio, "
                 "como nota de voz. Los audios de la persona te llegan transcriptos y marcados "
                 f"{VOICE_NOTE_TAG}. No recibís imágenes."),
    WEB_CHAT_CHANNEL: ("Estás conversando por el chat de un sitio web. Tu respuesta se muestra como mensaje de "
                       "texto plano, sin markdown."),
}


def where_text(channel: str) -> str:
    if channel == "whatsapp":
        return "una conversación por WhatsApp"
    if channel == WEB_CHAT_CHANNEL:
        return "una conversación por el chat de un sitio web"
    return "una llamada telefónica"


def analysis_system_prompt(workflow: Workflow, state: ConversationState) -> str:
    """El system message del extractor: `analysis.prompt` (vacio = el default de la plataforma) o, si quedo un
    `instructions` legacy y el prompt esta vacio, el default con esas instrucciones. Las {{variables}} se
    sustituyen; `{where}` se reemplaza por el canal (replace, no .format: el prompt del cliente puede tener
    llaves). La frase del resumen se suma si el agente la pide (atada a analysis.summary)."""
    analysis = workflow.analysis
    prompt = (analysis.prompt if analysis is not None else "").strip()
    if not prompt and analysis is not None and analysis.instructions.strip():
        prompt = DEFAULT_ANALYSIS_PROMPT + "\n\nINSTRUCCIONES:\n" + analysis.instructions.strip()
    prompt = prompt or DEFAULT_ANALYSIS_PROMPT
    prompt = variables.render(prompt, state, workflow).replace("{where}", where_text(state.channel))
    if analysis is not None and analysis.summary:
        prompt += SUMMARY_PROMPT
    return prompt


def render_workflow(workflow: Workflow) -> str:
    return yaml.safe_dump(workflow.model_dump(exclude_none=True), allow_unicode=True, sort_keys=False, width=1000)


def render_conversation(state: ConversationState) -> str:
    """Toda la conversacion, un mensaje por linea (los saltos de linea de un texto escrito se aplanan con " / ":
    si no, "\\nagente: ..." pareceria otro turno). Para la extraccion y el resumen de una derivacion."""
    whatsapp = state.channel == "whatsapp"
    return "\n".join(f"{_speaker(m, whatsapp)}: {_one_line(m.text)}" for m in state.messages)


def _speaker(message: Message, whatsapp: bool) -> str:
    if message.owner:
        return "dueño del número"
    if message.person:
        return f"{message.person} (persona del equipo)"
    if message.role == "assistant":
        return "agente"
    return "usuario (nota de voz)" if whatsapp and message.voice_note else "usuario"


def _one_line(text: str) -> str:
    if "\n" not in text and "\r" not in text:
        return text
    return " / ".join(line.strip() for line in text.splitlines() if line.strip())


def render_fields(workflow: Workflow, state: ConversationState | None = None) -> str:
    """Los campos del analisis tal como los define el agente, en su orden (las descripciones, con sus variables)."""
    fields = {}
    for name, spec in workflow.analysis_fields.items():
        data = spec.model_dump(include={"type", "options", "description"}, exclude_none=True)
        data["description"] = variables.render(data["description"], state, workflow)
        fields[name] = data
    return yaml.safe_dump(fields, allow_unicode=True, sort_keys=False, width=1000)


def build_extraction_prompt(workflow: Workflow, state: ConversationState) -> str:
    """El analisis: el agente, los campos, las variables visibles como contexto y la conversacion. El system
    message (rol e instrucciones del extractor) va aparte, en `analysis_system_prompt`."""
    known = {k: v for k, v in state.fields.items() if v is not None}
    context = variables.visible(state)
    context = f"VARIABLES:\n{json.dumps(context, ensure_ascii=False)}\n\n" if context else ""
    return (
        f"AGENTE: {workflow.agent.name}.\n\n"
        f"CAMPOS:\n{render_fields(workflow, state)}\n"
        f"{context}"
        f"CONVERSATION:\n{render_conversation(state)}\n\n"
        f"KNOWN FIELDS:\n{json.dumps(known, ensure_ascii=False)}"
    )


# ---------- conversacion ----------

# Tope de lo que se guarda de cada herramienta del cliente en el historial. El texto del recorte es fijo: el
# historial tiene que salir igual en cada turno, o el prefix cache de vLLM se pierde.
MAX_TOOL_ARGUMENTS = 2000
MAX_TOOL_RESULT = 4000
TRUNCATED = "… [recortado]"


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + TRUNCATED


def tool_history(calls: list[dict], results: dict[str, str]) -> list[dict]:
    """Las herramientas del cliente de una vuelta como van al historial del mensaje: {id, name, arguments, result},
    con los ids del proveedor y los textos recortados."""
    return [{"id": c["id"], "name": c["name"],
             "arguments": _clip(c.get("arguments") or "", MAX_TOOL_ARGUMENTS),
             "result": _clip(results.get(c["id"]) or "", MAX_TOOL_RESULT)} for c in calls]


def handoff_enabled(state: ConversationState | None) -> bool:
    """Si en esta conversacion el agente puede derivar: una llamada con areas (las fija el worker)."""
    return bool(state and state.channel == "voice" and state.progress.handoff_areas)


def build_system_prompt(workflow: Workflow, channel: str = "voice", state: ConversationState | None = None) -> str:
    """El canal y el prompt del agente tal cual, con sus {{variables}} sustituidas (app/conversation/variables.py).
    Sin estado (la vista previa del editor), el prompt sin renderizar."""
    return f"{CHANNEL[channel]}\n\n{variables.render(workflow.prompt.strip(), state, workflow)}"


def build_turn_messages(workflow: Workflow, state: ConversationState, user_message: str) -> list[dict]:
    """Por WhatsApp, los mensajes del usuario que llegaron como audio llevan VOICE_NOTE_TAG."""
    whatsapp = state.channel == "whatsapp"
    media = state.media if whatsapp else None
    content = _turn_text(user_message, bool(media and media.user_voice_note))
    # El del primer turno (progress.system_prompt): igual en toda la conversacion, para el prefix cache.
    system = state.progress.system_prompt or build_system_prompt(workflow, state.channel, state)
    return [{"role": "system", "content": system},
            *classic_history(state.messages, whatsapp), {"role": "user", "content": content}]


def classic_history(messages: list[Message], whatsapp: bool) -> list[dict]:
    """La conversacion como mensajes del chat. En una llamada derivada, lo que dijo la persona del equipo va como
    assistant con su nombre (`name`), y lo que dijo quien llama, como user.
    La respuesta que derivo (Message.handoff) va con su llamada a transfer_call y el resultado: sin eso el modelo
    ve que "te paso con X" solo alcanza y en la siguiente derivacion no llama a la herramienta.
    Las herramientas del cliente del turno (Message.tools) van igual: el assistant con sus llamadas (los ids que se
    guardaron), un tool por resultado y despues el texto de esa respuesta. Con eso el modelo no repite una consulta
    que ya hizo, y el historial sale igual en cada turno (prefix cache)."""
    out: list[dict] = []
    for i, m in enumerate(messages):
        item = {"role": m.role, "content": _turn_text(m.text, whatsapp and m.role == "user" and m.voice_note)}
        if m.person:
            item["name"] = "".join(c if c.isalnum() else "_" for c in m.person)[:64]
        if m.role == "assistant" and m.tools:
            calls = [{"id": t["id"], "type": "function", "function": {"name": t["name"], "arguments": t["arguments"]}}
                     for t in m.tools]
            results = [{"role": "tool", "tool_call_id": t["id"], "content": t["result"]} for t in m.tools]
            if m.handoff:
                call_id = f"call_handoff_{i}"
                calls.append({"id": call_id, "type": "function", "function": {
                    "name": "transfer_call", "arguments": json.dumps({"area": m.handoff}, ensure_ascii=False)}})
                results.append({"role": "tool", "tool_call_id": call_id, "content": _handoff_result(m.handoff)})
            out.append({**item, "content": None, "tool_calls": calls})
            out += results
            if item["content"]:
                out.append(item)
            continue
        if m.role == "assistant" and m.handoff:
            call_id = f"call_handoff_{i}"
            item["content"] = item["content"] or None
            item["tool_calls"] = [{"id": call_id, "type": "function", "function": {
                "name": "transfer_call", "arguments": json.dumps({"area": m.handoff}, ensure_ascii=False)}}]
            out += [item, {"role": "tool", "tool_call_id": call_id, "content": _handoff_result(m.handoff)}]
            continue
        out.append(item)
    return out


def _handoff_result(area: str) -> str:
    return f"Derivacion a {area} ejecutada; lo que paso despues sigue en la conversacion."


def _turn_text(text: str, voice_note: bool) -> str:
    return f"{VOICE_NOTE_TAG} {text}" if voice_note else text
