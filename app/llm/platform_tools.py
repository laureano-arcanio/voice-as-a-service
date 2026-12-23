"""Herramientas de la plataforma: terminar la conversacion, pasar la llamada a una persona, buscar en la base de
conocimiento y mandar sus fotos y videos. Las ve el modelo junto con las del cliente (function calling). end_call,
transfer_call, repeat_last_reply y send_media no se ejecutan: cambian el estado del turno y el worker corta o deriva
despues de decir lo que el modelo escribio en ese mensaje. search_knowledge sí se ejecuta (vuelve al modelo con el
resultado). Las usa el motor con el LLM de Atentina (o BYOK) y con tu propio agente (app/llm/external.py)."""
import json

from ..conversation.models import AgentTurn, ConversationState, Workflow
from ..conversation.suggested import KNOWLEDGE_MEDIA_WHEN, REPEAT_WHEN
from ..conversation.workflow import OFF_TOPIC_ID

END_CALL = "end_call"
TRANSFER_CALL = "transfer_call"
REPEAT_LAST = "repeat_last_reply"
SEARCH_KNOWLEDGE = "search_knowledge"
SEND_MEDIA = "send_media"
NAMES = (END_CALL, TRANSFER_CALL, REPEAT_LAST, SEND_MEDIA)
# Tope de medios por respuesta, compartido con las herramientas (media_store.MAX_MEDIA_PER_TURN).
SEND_MEDIA_MAX = 5
# Motivo de end_call: fuera de tema corta sin completar; cualquier otro cierre va con terminada.
FINISHED, OFF_TOPIC_REASON = "terminada", OFF_TOPIC_ID


def end_call_tool() -> dict:
    """motivo: terminada (cierre normal) o fuera de tema (la conversacion no tenia que ver con el objetivo)."""
    return {"type": "function", "function": {
        "name": END_CALL,
        "description": "Termina la conversacion despues de decir lo que escribiste en este mensaje (la despedida).",
        "parameters": {"type": "object", "properties": {
            "motivo": {"type": "string", "enum": [FINISHED, OFF_TOPIC_REASON],
                       "description": f"{OFF_TOPIC_REASON}: la conversacion no tiene que ver con el objetivo "
                                      f"del agente. {FINISHED}: cualquier otro cierre."}},
            "required": []},
    }}


# Protocolo de repeat_last_reply: lo que hace la herramienta. El cuando es de la definicion (repeat_when).
REPEAT_WHAT = " la última respuesta tal cual. No escribas texto en este turno: llamá a esta herramienta y nada más."


def repeat_last_reply_tool(when: str = REPEAT_WHEN) -> dict:
    """Repite la ultima respuesta tal cual (docs/features/ATENCION_TURNO.md): la sustitucion la hace el motor
    (app/conversation/engine.py), que ademas respeta el texto si el modelo escribio algo. `when`:
    turn_attention.repeat_when, sin la puntuacion final; vacio = sin cuando."""
    when = " ".join(when.split()).rstrip(".,;: ")
    return {"type": "function", "function": {
        "name": REPEAT_LAST,
        "description": (f"{when}, repetí" if when else "Repetí") + REPEAT_WHAT,
        "parameters": {"type": "object", "properties": {}, "required": []},
    }}


def transfer_call_tool(areas: list[dict], channel: str = "voice") -> dict:
    """Las areas de la conversacion (state.progress.handoff_areas): nombre, cuando pasarla, horario y si atiende ahora.
    Una cerrada que redirige fuera de horario atiende igual: sigue por el area siguiente."""
    from ..services.handoff import is_open     # services importa conversation: aca, para no hacer un ciclo
    lines = []
    for a in areas:
        when = " ".join((a.get("when") or "").split()).rstrip(".")
        hours = a.get("schedule_text") or ""
        now = "atiende ahora" if is_open(a.get("schedule")) or a.get("redirects") else "cerrada ahora"
        lines.append(f"{a['name']}{' (' + when + ')' if when else ''}: {hours + ', ' if hours else ''}{now}")
    return {"type": "function", "function": {
        "name": TRANSFER_CALL,
        "description": (f"Pasa la {'conversacion' if channel == 'whatsapp' else 'llamada'} a una persona del equipo del "
                        "area, despues de decir lo que escribiste en este mensaje. Areas: " + "; ".join(lines)),
        "parameters": {"type": "object", "properties": {"area": {"type": "string", "enum": [a["name"] for a in areas]}},
                       "required": ["area"]},
    }}


# Protocolo del resultado de search_knowledge, al final de la descripcion (como RESULT_NOTE en las herramientas).
SEARCH_KNOWLEDGE_RESULT_NOTE = 'Devuelve {"results": [{"base", "title", "content"}]} o {"results": []}.'
# Textos fijos del error de search_knowledge (protocolo): base que no es del agente o busqueda que falla.
KNOWLEDGE_BASE_UNKNOWN = "base desconocida"
KNOWLEDGE_SEARCH_FAILED = "no se pudo buscar"


def knowledge_error(reason: str) -> str:
    """Lo que recibe el modelo si search_knowledge no puede buscar (protocolo)."""
    return json.dumps({"results": [], "error": reason}, ensure_ascii=False)


def search_knowledge_tool(bases: list[dict], when: str) -> dict:
    """La base de conocimiento del agente (docs/features/CONOCIMIENTO.md): busca en las bases del cliente.
    `bases`: [{slug, name, description}] ya resueltas (de la definicion por slug). `when`: knowledge.when, sin la
    puntuacion final; vacio = sin cuando. `base` solo con mas de una (enum, como las areas de transfer_call)."""
    when = " ".join(when.split()).rstrip(".,;: ")
    lines = []
    for b in bases:
        desc = " ".join((b.get("description") or "").split()).rstrip(".")
        lines.append(f"{b['name']}{' (' + desc + ')' if desc else ''}")
    description = (f"{when}, buscá en la base de conocimiento de la empresa." if when
                   else "Buscá en la base de conocimiento de la empresa.")
    if lines:
        description += " Bases: " + "; ".join(lines) + "."
    description += " " + SEARCH_KNOWLEDGE_RESULT_NOTE
    properties = {"query": {"type": "string", "description": "Qué buscar, en una frase o en palabras."}}
    required = ["query"]
    if len(bases) > 1:
        properties["base"] = {"type": "string", "enum": [b["slug"] for b in bases],
                              "description": "En qué base buscar."}
    return {"type": "function", "function": {
        "name": SEARCH_KNOWLEDGE,
        "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required},
    }}


def send_media_tool(when: str = KNOWLEDGE_MEDIA_WHEN) -> dict:
    """Manda fotos o videos de la base de conocimiento con la respuesta (docs/features/CONOCIMIENTO.md, Medios).
    `when`: knowledge.media_when, sin la puntuacion final; vacio = sin cuando. Lo ofrece `tools_for` solo con
    `progress.knowledge_send_media` (canal que muestra medios y alguna base del agente con medios)."""
    when = " ".join(when.split()).rstrip(".,;: ")
    description = ((f"{when}, mandá con tu respuesta las imágenes o videos de la búsqueda (ids de media)." if when
                    else "Mandá con tu respuesta las imágenes o videos de la búsqueda (ids de media)."))
    return {"type": "function", "function": {
        "name": SEND_MEDIA,
        "description": description,
        "parameters": {"type": "object", "properties": {
            "ids": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": SEND_MEDIA_MAX,
                    "description": "Ids de los medios que devolvió la búsqueda (search_knowledge)."}},
            "required": ["ids"]},
    }}


def tools_for(state: ConversationState, workflow: Workflow | None = None,
              knowledge: list[dict] | None = None) -> list[dict]:
    """end_call siempre; transfer_call si la conversacion tiene areas. Por WhatsApp de texto las llena _turn, solo las
    que tienen plantilla (app/whatsapp/service.py). repeat_last_reply solo en voz y solo si el agente activo la
    atencion del turno con la repeticion (turn_attention; una definicion sin el bloque no cambia nada).
    search_knowledge si el agente tiene base de conocimiento y `knowledge` trae sus bases resueltas (origen
    plataforma, se ejecuta). send_media si ademas la conversacion decidio ofrecerlo
    (state.progress.knowledge_send_media). Se usa por `offered`."""
    tools = [end_call_tool()]
    if workflow is not None and workflow.knowledge is not None and knowledge:
        tools.append(search_knowledge_tool(knowledge, workflow.knowledge.when))
        if state.progress.knowledge_send_media:
            tools.append(send_media_tool(workflow.knowledge.media_when))
    if state.channel == "voice" and workflow is not None:
        attention = workflow.turn_attention
        if attention is not None and attention.enabled and attention.repeat_last_reply:
            tools.append(repeat_last_reply_tool(attention.repeat_when))
    if state.progress.handoff_areas:
        tools.append(transfer_call_tool(state.progress.handoff_areas, state.channel))
    return tools


PLATFORM, CLIENT = "platform", "client"


def _offered(state: ConversationState, workflow: Workflow | None, client_tools: list[dict] | None,
             knowledge: list[dict] | None) -> list[tuple]:
    platform = tools_for(state, workflow, knowledge)
    # Una herramienta del cliente con el nombre de una de plataforma (search_knowledge, send_media) no se ofrece:
    # dos funciones con el mismo nombre dan 400 en el proveedor. La validacion al guardar lo evita; aca es la
    # defensa del motor.
    taken = {t["function"]["name"] for t in platform} & {SEARCH_KNOWLEDGE, SEND_MEDIA}
    client = [t for t in client_tools or [] if t["function"]["name"] not in taken]
    return [*((t, PLATFORM) for t in platform), *((t, CLIENT) for t in client)]


def offered(state: ConversationState, workflow: Workflow | None = None,
            client_tools: list[dict] | None = None, knowledge: list[dict] | None = None) -> list[dict]:
    """Las herramientas que ve el modelo en el turno, en formato OpenAI: las de la plataforma primero y despues las
    del cliente (client_tools: TurnTools.openai_tools()). La unica fuente de los clientes LLM, tu propio agente, el
    registro por llamada (Progress.model_tools) y la vista previa del editor."""
    return [tool for tool, _ in _offered(state, workflow, client_tools, knowledge)]


def model_tools(state: ConversationState, workflow: Workflow | None = None,
                client_tools: list[dict] | None = None, knowledge: list[dict] | None = None) -> list[dict]:
    """Lo mismo que `offered`, para mostrar: {name, origin, description, parameters}. El origen (platform o client)
    sale de la posicion y no del nombre: un cliente puede usar de slug un nombre de la plataforma."""
    return [{"name": tool["function"]["name"], "origin": origin, "description": tool["function"]["description"],
             "parameters": tool["function"]["parameters"]}
            for tool, origin in _offered(state, workflow, client_tools, knowledge)]


def _args(raw: str) -> dict:
    try:
        args = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return {}
    return args if isinstance(args, dict) else {}


def apply(turn: AgentTurn, calls: list[dict], state: ConversationState) -> None:
    """Las llamadas a end_call, transfer_call y repeat_last_reply ({name, arguments}) en el turno. Solo lee las
    claves que conoce: un argumento desconocido (ej. un `outcome` de un endpoint viejo) se ignora sin error.
    Cortar gana: no se deriva una conversacion terminada. repeat_last_reply no cambia status: un turno repetido
    no completa ni dispara la extraccion."""
    for call in calls:
        args = _args(call.get("arguments") or "")
        if call["name"] == END_CALL:
            turn.status = "completed"
            if args.get("motivo") == OFF_TOPIC_REASON:
                turn.end_reason = "off_topic"
        elif call["name"] == TRANSFER_CALL and isinstance(args.get("area"), str) and state.progress.handoff_areas:
            turn.handoff = args["area"]
        elif call["name"] == REPEAT_LAST:
            turn.repeat = True
        elif call["name"] == SEND_MEDIA and isinstance(args.get("ids"), list):
            out = list(turn.knowledge_media or [])
            for raw_id in args["ids"]:
                # Un id que no es texto no es un id de la búsqueda: se rechaza con el motivo fijo de hoy.
                media_id = raw_id.strip() if isinstance(raw_id, str) else str(raw_id)
                if media_id and media_id not in out:
                    out.append(media_id)
            turn.knowledge_media = out or None
    if turn.status == "completed":
        turn.handoff = None


UNAVAILABLE = "herramienta no disponible en el turno"


def unavailable(names: list[str]) -> dict:
    """Entrada de control de la traza: el modelo pidio herramientas que el turno no tiene (no se ejecutan)."""
    return {"kind": "control", "input": ", ".join(names), "ms": 0, "output": UNAVAILABLE}
