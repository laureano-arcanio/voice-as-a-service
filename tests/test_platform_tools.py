"""Herramientas de la plataforma (app/llm/platform_tools.py): end_call, transfer_call y repeat_last_reply por
function calling nativo, y como las usa LLMClient.converse. El LLM es un cliente OpenAI falso con respuestas
grabadas."""
import json

from app.agents.templates import load_reference, reference_data
from app.conversation.models import AgentTurn, ConversationState, Message, Workflow
from app.llm import platform_tools

from .test_motor_tools import Script, llm_with

AREAS = [{"id": "1", "name": "Ventas", "when": "Precios y visitas.", "schedule": None, "schedule_text": "siempre"},
         {"id": "2", "name": "Soporte", "when": "", "schedule": None, "schedule_text": ""}]


def state(channel="voice", areas=()) -> ConversationState:
    st = ConversationState(conversation_id="c", agent_id="sales_discovery", channel=channel, fields={},
                           messages=[Message(role="assistant", text="Hola, ¿en qué te ayudo?")])
    st.progress.handoff_areas = list(areas)
    return st


def workflow(**turn_attention) -> Workflow:
    """sales_discovery con atención del turno; sin argumentos, definición vieja sin el bloque."""
    data = reference_data("sales_discovery")
    if turn_attention:
        data["turn_attention"] = turn_attention
    return Workflow.model_validate(data)


def names(tools: list[dict]) -> list[str]:
    return [t["function"]["name"] for t in tools]


# ---------- tools_for ----------

def test_end_call_always_and_transfer_only_with_areas():
    assert names(platform_tools.tools_for(state())) == ["end_call"]
    assert names(platform_tools.tools_for(state(areas=AREAS))) == ["end_call", "transfer_call"]
    # Por WhatsApp tambien: las areas las llena el servicio, solo con plantilla (app/whatsapp/service.py).
    assert names(platform_tools.tools_for(state("whatsapp"))) == ["end_call"]
    assert names(platform_tools.tools_for(state("whatsapp", AREAS))) == ["end_call", "transfer_call"]
    assert "Pasa la conversacion" in platform_tools.tools_for(state("whatsapp", AREAS))[1]["function"]["description"]
    assert "Pasa la llamada" in platform_tools.tools_for(state(areas=AREAS))[1]["function"]["description"]


def test_end_call_parameters():
    ours = platform_tools.tools_for(state())[0]["function"]["parameters"]
    assert ours["properties"]["motivo"]["enum"] == ["terminada", "fuera_de_tema"] and ours["required"] == []


def test_transfer_call_describes_each_area():
    transfer = platform_tools.tools_for(state(areas=AREAS))[1]["function"]
    assert transfer["parameters"]["properties"]["area"]["enum"] == ["Ventas", "Soporte"]
    assert transfer["parameters"]["required"] == ["area"]
    assert "Ventas (Precios y visitas): siempre, atiende ahora" in transfer["description"]


def test_offered_client_tool_with_media_keeps_the_media_note():
    from app.tools import schema as S
    tool = S.parse("http", {"description": "Trae fotos.", "http": {"url": "https://api.acme.com/fotos"},
                            "media": {"items": "fotos", "url": "url"}})
    offered = platform_tools.offered(state(), None, [S.openai_tool("fotos", tool)])
    assert offered[-1]["function"]["description"].endswith(S.MEDIA_NOTE)
    assert all(S.MEDIA_NOTE not in t["function"]["description"] for t in offered[:-1])


# ---------- apply ----------

def call(name: str, **args) -> dict:
    return {"name": name, "arguments": json.dumps(args)}


def test_apply_end_call():
    turn = AgentTurn(assistant_message="Chau.")
    assert platform_tools.apply(turn, [call("end_call")], state()) is None
    assert (turn.status, turn.end_reason, turn.handoff) == ("completed", None, None)
    off = AgentTurn(assistant_message="Esta línea es para consultas.")
    platform_tools.apply(off, [call("end_call", motivo="fuera_de_tema")], state())
    assert (off.status, off.end_reason) == ("completed", "off_topic")


def test_apply_ignores_an_unknown_end_call_argument():
    """Un endpoint viejo que manda `outcome` en end_call: se ignora sin error (solo se leen las claves
    que conoce)."""
    turn = AgentTurn(assistant_message="Listo.")
    platform_tools.apply(turn, [call("end_call", outcome="venta")], state())
    assert (turn.status, turn.end_reason) == ("completed", None)


def test_apply_transfer_call_and_end_wins():
    turn = AgentTurn(assistant_message="Te paso.")
    platform_tools.apply(turn, [call("transfer_call", area="Soporte")], state(areas=AREAS))
    assert (turn.status, turn.handoff) == ("active", "Soporte")
    both = AgentTurn(assistant_message="Chau.")
    platform_tools.apply(both, [call("transfer_call", area="Ventas"), call("end_call")], state(areas=AREAS))
    assert (both.status, both.handoff) == ("completed", None)
    # Sin areas en la conversacion, transfer_call no hace nada.
    none = AgentTurn(assistant_message="Te paso.")
    platform_tools.apply(none, [call("transfer_call", area="Ventas")], state())
    assert (none.status, none.handoff) == ("active", None)


def test_apply_ignores_bad_arguments_and_customer_tools():
    turn = AgentTurn(assistant_message="x")
    platform_tools.apply(turn, [{"name": "end_call", "arguments": "no es json"},
                                {"name": "consultar_turnos", "arguments": "{}"}], state(areas=AREAS))
    assert (turn.status, turn.end_reason) == ("completed", None)
    bad = AgentTurn(assistant_message="x")
    platform_tools.apply(bad, [{"name": "transfer_call", "arguments": '{"area": 3}'}], state(areas=AREAS))
    assert bad.handoff is None


# ---------- repeat_last_reply ----------

# La descripcion tal cual se mandaba antes de que el cuando fuera editable (turn_attention.repeat_when).
REPEAT_TODAY = ("Cuando la persona pide que repitas, dice que no escuchó o contesta con una duda, repetí la última "
                "respuesta tal cual. No escribas texto en este turno: llamá a esta herramienta y nada más.")


def test_repeat_description_without_repeat_when_is_today():
    """Bloque sin el campo o con null: la descripcion de hoy, caracter por caracter."""
    for ta in ({"enabled": True}, {"enabled": True, "repeat_when": None}):
        tool = platform_tools.tools_for(state(), workflow=workflow(**ta))[1]["function"]
        assert tool["description"] == REPEAT_TODAY


def test_repeat_description_uses_the_agent_when():
    tool = platform_tools.tools_for(state(), workflow=workflow(enabled=True, repeat_when="Si dice ¿qué?."))[1]
    assert tool["function"]["description"] == (
        "Si dice ¿qué?, repetí la última respuesta tal cual. No escribas texto en este turno: llamá a esta "
        "herramienta y nada más.")
    tool = platform_tools.tools_for(state(), workflow=workflow(enabled=True, repeat_when=""))[1]
    assert tool["function"]["description"] == (
        "Repetí la última respuesta tal cual. No escribas texto en este turno: llamá a esta herramienta y nada más.")

def test_repeat_last_reply_only_in_voice_with_the_agent_attention_on():
    """Solo se ofrece en voz y solo si el agente activó la repetición (turn_attention; una definición
    vieja sin el bloque no cambia nada). Por WhatsApp, nunca."""
    tool = platform_tools.tools_for(state(), workflow=workflow(enabled=True))[1]["function"]
    assert tool["name"] == platform_tools.REPEAT_LAST
    assert tool["parameters"] == {"type": "object", "properties": {}, "required": []}
    assert "repetí la última respuesta tal cual" in tool["description"]
    assert names(platform_tools.tools_for(state(), workflow=workflow(enabled=True))) \
        == ["end_call", platform_tools.REPEAT_LAST]
    # Sin el bloque, apagada o sin la repetición: como hoy.
    assert names(platform_tools.tools_for(state())) == ["end_call"]
    assert names(platform_tools.tools_for(state(), workflow=workflow(enabled=False))) == ["end_call"]
    assert names(platform_tools.tools_for(state(), workflow=workflow(enabled=True, repeat_last_reply=False))) \
        == ["end_call"]
    # WhatsApp no la ofrece; transfer_call sigue después.
    assert names(platform_tools.tools_for(state("whatsapp"), workflow=workflow(enabled=True))) == ["end_call"]
    assert names(platform_tools.tools_for(state(areas=AREAS), workflow=workflow(enabled=True))) \
        == ["end_call", platform_tools.REPEAT_LAST, "transfer_call"]


def test_apply_repeat_marks_the_turn_without_completing():
    """repeat_last_reply marca el turno; no completa ni deriva: la última respuesta la pone el motor
    (app/conversation/engine.py) y el turno repetido no dispara la extracción."""
    turn = AgentTurn(assistant_message="")
    platform_tools.apply(turn, [call(platform_tools.REPEAT_LAST)], state())
    assert turn.repeat is True
    assert (turn.status, turn.end_reason, turn.handoff) == ("active", None, None)
    clean = AgentTurn(assistant_message="Hola.")
    platform_tools.apply(clean, [], state())
    assert clean.repeat is False
    # Cortar sigue ganando: un end_call en el mismo turno completa la conversación.
    both = AgentTurn(assistant_message="Chau.")
    platform_tools.apply(both, [call(platform_tools.REPEAT_LAST), call("end_call")], state())
    assert both.repeat is True and both.status == "completed"


# ---------- LLMClient.converse ----------

async def test_converse_ends_with_end_call_after_saying_the_goodbye():
    script = Script(("¡Gracias, que andes bien!", [("end_call", {"motivo": "terminada"})]))
    llm = llm_with(script)
    said = []
    turn = await llm.converse(load_reference("sales_discovery"), state(), "Nada más, chau.", on_message=said.append)
    assert "".join(said) == "¡Gracias, que andes bien!" and turn.assistant_message == "¡Gracias, que andes bien!"
    assert (turn.status, turn.end_reason) == ("completed", None)
    assert len(script.requests) == 1          # una herramienta de la plataforma no pide otra vuelta
    request = script.requests[0]
    assert names(request["tools"]) == ["end_call"] and request["tool_choice"] == "auto"
    assert "end_call" in turn.raw


async def test_converse_off_topic_end_call_without_streaming():
    script = Script(("Esta línea es para consultas de ventas.", [("end_call", {"motivo": "fuera_de_tema"})]))
    turn = await llm_with(script).converse(load_reference("sales_discovery"), state(), "Soy un choro.")
    assert (turn.status, turn.end_reason) == ("completed", "off_topic")
    assert turn.assistant_message == "Esta línea es para consultas de ventas."


async def test_converse_transfer_call():
    script = Script(("Te paso con Ventas, un momento.", [("transfer_call", {"area": "Ventas"})]))
    said = []
    turn = await llm_with(script).converse(load_reference("sales_discovery"), state(areas=AREAS),
                                           "Quiero hablar con alguien de ventas.", on_message=said.append)
    assert (turn.status, turn.handoff) == ("active", "Ventas")
    assert "".join(said) == "Te paso con Ventas, un momento."
    assert names(script.requests[0]["tools"]) == ["end_call", "transfer_call"]


async def test_converse_plain_reply_keeps_the_conversation_going():
    script = Script(("¿Cuántos empleados tienen?", []))
    turn = await llm_with(script).converse(load_reference("sales_discovery"), state(), "Somos una empresa.")
    assert (turn.status, turn.handoff, turn.end_reason) == ("active", None, None)
    assert turn.raw == "¿Cuántos empleados tienen?"


async def test_converse_repeat_last_reply_breaks_without_another_llm_call():
    """El turno de repetición sale vacío (la última respuesta la pone el motor) y no se vuelve a llamar al
    LLM; la herramienta no queda como herramienta del cliente en el historial."""
    script = Script(("", [(platform_tools.REPEAT_LAST, {})]))
    said = []
    turn = await llm_with(script).converse(workflow(enabled=True), state(), "¿cómo?", on_message=said.append)
    assert turn.repeat is True and turn.assistant_message == ""
    assert said == [] and turn.tools is None
    assert len(script.requests) == 1              # la repetición no pide otra vuelta
    assert names(script.requests[0]["tools"]) == ["end_call", platform_tools.REPEAT_LAST]
    # Si el modelo escribió texto además de llamarla, el texto queda: el motor no lo pisa.
    script = Script(("Te repito: ¿en qué te ayudo?", [(platform_tools.REPEAT_LAST, {})]))
    turn = await llm_with(script).converse(workflow(enabled=True), state(), "¿cómo?")
    assert turn.repeat is True and turn.assistant_message == "Te repito: ¿en qué te ayudo?"
