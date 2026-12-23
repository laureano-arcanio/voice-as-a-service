"""Prompts del motor: la definicion del agente y el protocolo de la plataforma, nada mas.

Lo que cambia como se comporta el agente esta en su definicion, con un texto sugerido y editable
(app/conversation/suggested.py): el `prompt`, las instrucciones de cada canal (`channels`) y el resumen del
analisis (`analysis.summary_instructions`). Aca queda el protocolo: marcas, formato del historial y del pedido del
analisis (AGENTS.md, "Reglas de desarrollo"). El texto para la voz lo normaliza la plataforma antes del TTS
(app/voice/speech_text.py); terminar y derivar son herramientas (app/llm/platform_tools.py)."""
import json
from typing import Any

import yaml

from app.conversation import variables
from app.conversation.models import (
    KNOWLEDGE_MEDIA_SENT,
    WEB_CHAT_CHANNEL,
    ConversationState,
    Message,
    Workflow,
)

DEFAULT_ANALYSIS_PROMPT = """Sos el extractor de datos de {where}. No hablás con nadie: leés la conversación entre el agente y el usuario y devolvés, para cada campo, el valor que dio el usuario, o null si no lo dio. Cada campo con su tipo y su descripción. KNOWN FIELDS son los datos ya guardados."""
# Marca de los mensajes del usuario que llegaron como audio (WhatsApp): son una transcripcion.
VOICE_NOTE_TAG = "[nota de voz transcripta]"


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
    llaves). `analysis.summary_instructions` se suma si el agente pide resumen (analysis.summary) y no esta vacio;
    es texto literal, sin {{variables}}."""
    analysis = workflow.analysis
    prompt = (analysis.prompt if analysis is not None else "").strip()
    if not prompt and analysis is not None and analysis.instructions.strip():
        prompt = DEFAULT_ANALYSIS_PROMPT + "\n\nINSTRUCCIONES:\n" + analysis.instructions.strip()
    prompt = prompt or DEFAULT_ANALYSIS_PROMPT
    prompt = variables.render(prompt, state, workflow).replace("{where}", where_text(state.channel))
    if analysis is not None and analysis.summary and analysis.summary_instructions.strip():
        prompt += " " + analysis.summary_instructions.strip()
    if (workflow.knowledge is not None and workflow.knowledge.gaps.enabled
            and workflow.knowledge.gaps.instructions.strip()):
        prompt += " " + workflow.knowledge.gaps.instructions.strip()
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


# El pedido del analisis (mensaje del usuario al extractor): la estructura es protocolo (app/llm/protocol.py).
# format() no reinterpreta las llaves de lo que se sustituye: un nombre o un mensaje con llaves sale tal cual.
EXTRACTION_REQUEST = ("AGENTE: {agent}.\n\nCAMPOS:\n{fields}\n{variables}CONVERSATION:\n{conversation}\n\n"
                      "KNOWN FIELDS:\n{known}")
EXTRACTION_VARIABLES = "VARIABLES:\n{variables}\n\n"


def build_extraction_prompt(workflow: Workflow, state: ConversationState) -> str:
    """El analisis: el agente, los campos, las variables visibles como contexto y la conversacion. El system
    message (rol e instrucciones del extractor) va aparte, en `analysis_system_prompt`."""
    known = {k: v for k, v in state.fields.items() if v is not None}
    context = variables.visible(state)
    context = EXTRACTION_VARIABLES.format(variables=json.dumps(context, ensure_ascii=False)) if context else ""
    return EXTRACTION_REQUEST.format(agent=workflow.agent.name, fields=render_fields(workflow, state),
                                     variables=context, conversation=render_analysis_conversation(state),
                                     known=json.dumps(known, ensure_ascii=False))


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


# ---------- análisis: la conversación con las herramientas ----------

# Tope de recursos (protocolo) de las líneas de herramienta en el pedido del análisis: argumentos y resultado por
# línea, y el total de las líneas de la más nueva a la más vieja (~6k tokens como máximo, contra 32.768 de
# contexto y el RUN_TIMEOUT de 120 s). Las que no entran en el total van sin resultado.
ANALYSIS_TOOL_LINE = "herramienta {name}({arguments}) → {result}"
ANALYSIS_TOOL_CALL = "herramienta {name}({arguments})"
ANALYSIS_RESULT_OMITTED = "[resultado omitido por tamaño]"
ANALYSIS_TOOL_ARGUMENTS = 500
ANALYSIS_TOOL_RESULT = 1500
ANALYSIS_TOOLS_BUDGET = 20_000


def _json_text(value: Any) -> str:
    """El texto de un argumento o resultado guardado: los de conversaciones viejas pueden ser dict."""
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def _tools_of(message: Message) -> list[dict]:
    """Message.tools como lista de dicts; tolera una conversación vieja guardada con un solo dict."""
    tools = message.tools
    if not tools:
        return []
    if isinstance(tools, dict):
        tools = [tools]
    return [t for t in tools if isinstance(t, dict)]


def _analysis_tool_line(name: str, arguments: Any, result: Any, *, omitted: bool = False) -> str:
    args = _one_line(_clip(_json_text(arguments), ANALYSIS_TOOL_ARGUMENTS))
    name = _one_line(str(name or ""))
    if result is None or result == "":
        return ANALYSIS_TOOL_CALL.format(name=name, arguments=args)
    text = ANALYSIS_RESULT_OMITTED if omitted else _one_line(_clip(_json_text(result), ANALYSIS_TOOL_RESULT))
    return ANALYSIS_TOOL_LINE.format(name=name, arguments=args, result=text)


def render_analysis_conversation(state: ConversationState) -> str:
    """La conversación para el extractor: un mensaje o una herramienta por línea. El formato de
    `render_conversation` y, en cada respuesta del agente, las líneas de lo que hizo en orden: las herramientas del
    cliente (`Message.tools`), la repetición, el texto, la derivación (`Message.handoff`) y el cierre
    (`Message.end_call`). `render_conversation` no cambia: el resumen para la persona del equipo no tiene que ver
    los resultados de las APIs del cliente."""
    whatsapp = state.channel == "whatsapp"
    # Cada entrada: ("text", línea) o ("tool", nombre, argumentos, resultado); resultado None si no tuvo.
    items: list[tuple] = []
    for m in state.messages:
        agent = m.role == "assistant" and not m.person and not m.owner
        if agent:
            for t in _tools_of(m):
                items.append(("tool", t.get("name"), t.get("arguments"), t.get("result")))
            if m.repeat:
                items.append(("tool", "repeat_last_reply", {}, None))
        items.append(("text", f"{_speaker(m, whatsapp)}: {_one_line(m.text)}"))
        if agent:
            if m.handoff:
                items.append(("tool", "transfer_call", {"area": m.handoff}, handoff_result(m.handoff)))
            if m.knowledge_media:
                items.append(("tool", "send_media", {"ids": [x["id"] for x in m.knowledge_media]},
                              send_media_result(m.knowledge_media)))
            if m.end_call:
                items.append(("tool", "end_call", {"motivo": m.end_call}, None))
    # Presupuesto: de la herramienta más nueva a la más vieja; las que no entran, sin resultado.
    rendered = [""] * len(items)
    remaining = ANALYSIS_TOOLS_BUDGET
    for i in range(len(items) - 1, -1, -1):
        item = items[i]
        if item[0] == "text":
            rendered[i] = item[1]
            continue
        _, name, arguments, result = item
        line = _analysis_tool_line(name, arguments, result)
        has_result = result is not None and result != ""
        if has_result and len(line) > remaining:
            line = _analysis_tool_line(name, arguments, result, omitted=True)
        rendered[i] = line
        remaining -= len(line)
    return "\n".join(line for line in rendered if line)


def handoff_enabled(state: ConversationState | None) -> bool:
    """Si en esta conversacion el agente puede derivar: una llamada con areas (las fija el worker)."""
    return bool(state and state.channel == "voice" and state.progress.handoff_areas)


def channel_instructions(workflow: Workflow, channel: str) -> str:
    """Las instrucciones del canal de la definicion (channels; el sugerido si faltan), sin espacios de borde."""
    settings = getattr(workflow.channels, channel, None) or workflow.channels.voice
    return settings.instructions.strip()


def build_system_prompt(workflow: Workflow, channel: str = "voice", state: ConversationState | None = None) -> str:
    """Las instrucciones del canal (texto literal) y el prompt del agente, con sus {{variables}} sustituidas
    (app/conversation/variables.py). Sin estado (la vista previa del editor), el prompt sin renderizar. Con las
    instrucciones vacias, solo el prompt; con los dos vacios, "" (build_turn_messages no manda system)."""
    prompt = variables.render(workflow.prompt.strip(), state, workflow)
    head = channel_instructions(workflow, channel)
    return f"{head}\n\n{prompt}" if head else prompt


def build_turn_messages(workflow: Workflow, state: ConversationState, user_message: str) -> list[dict]:
    """Por WhatsApp, los mensajes del usuario que llegaron como audio llevan VOICE_NOTE_TAG."""
    whatsapp = state.channel == "whatsapp"
    media = state.media if whatsapp else None
    content = _turn_text(user_message, bool(media and media.user_voice_note))
    # El del primer turno (progress.system_prompt): igual en toda la conversacion, para el prefix cache.
    system = state.progress.system_prompt
    if system is None:
        system = build_system_prompt(workflow, state.channel, state)
    head = [{"role": "system", "content": system}] if system else []
    return [*head, *classic_history(state.messages, whatsapp), {"role": "user", "content": content}]


def classic_history(messages: list[Message], whatsapp: bool) -> list[dict]:
    """La conversacion como mensajes del chat. En una llamada derivada, lo que dijo la persona del equipo va como
    assistant con su nombre (`name`), y lo que dijo quien llama, como user.
    La respuesta que derivo (Message.handoff) va con su llamada a transfer_call y el resultado: sin eso el modelo
    ve que "te paso con X" solo alcanza y en la siguiente derivacion no llama a la herramienta.
    Las herramientas del cliente del turno (Message.tools) van igual: el assistant con sus llamadas (los ids que se
    guardaron), un tool por resultado y despues el texto de esa respuesta. Los medios de la base que pidio
    send_media (Message.knowledge_media) van con su llamada y el resultado enviados/no_enviados. Con eso el modelo
    no repite una consulta que ya hizo, y el historial sale igual en cada turno (prefix cache)."""
    out: list[dict] = []
    for i, m in enumerate(messages):
        item = {"role": m.role, "content": _turn_text(m.text, whatsapp and m.role == "user" and m.voice_note)}
        if m.person:
            item["name"] = "".join(c if c.isalnum() else "_" for c in m.person)[:64]
        if m.role == "assistant" and (m.tools or m.knowledge_media):
            calls = [{"id": t["id"], "type": "function", "function": {"name": t["name"], "arguments": t["arguments"]}}
                     for t in m.tools or []]
            results = [{"role": "tool", "tool_call_id": t["id"], "content": t["result"]} for t in m.tools or []]
            if m.handoff:
                call_id = f"call_handoff_{i}"
                calls.append({"id": call_id, "type": "function", "function": {
                    "name": "transfer_call", "arguments": json.dumps({"area": m.handoff}, ensure_ascii=False)}})
                results.append({"role": "tool", "tool_call_id": call_id, "content": handoff_result(m.handoff)})
            if m.knowledge_media:
                call_id = f"call_send_media_{i}"
                calls.append({"id": call_id, "type": "function", "function": {
                    "name": "send_media", "arguments": json.dumps(
                        {"ids": [x["id"] for x in m.knowledge_media]}, ensure_ascii=False)}})
                results.append({"role": "tool", "tool_call_id": call_id,
                                "content": send_media_result(m.knowledge_media)})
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
            out += [item, {"role": "tool", "tool_call_id": call_id, "content": handoff_result(m.handoff)}]
            continue
        out.append(item)
    return out


def handoff_result(area: str) -> str:
    """Resultado de transfer_call en el historial (protocolo, app/llm/protocol.py)."""
    return f"Derivacion a {area} ejecutada; lo que paso despues sigue en la conversacion."


def send_media_result(items: list[dict]) -> str:
    """Resultado de send_media en el historial: los ids de knowledge_media que se enviaron y los rechazados con su
    motivo fijo (protocolo, app/llm/protocol.py). `items`: [{id, estado}]."""
    enviados = [x["id"] for x in items if x.get("estado") == KNOWLEDGE_MEDIA_SENT]
    no_enviados = [{"id": x["id"], "motivo": x.get("estado")} for x in items
                   if x.get("estado") != KNOWLEDGE_MEDIA_SENT]
    return json.dumps({"enviados": enviados, "no_enviados": no_enviados}, ensure_ascii=False)


def _turn_text(text: str, voice_note: bool) -> str:
    return f"{VOICE_NOTE_TAG} {text}" if voice_note else text
