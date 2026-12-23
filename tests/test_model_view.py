"""Lo que recibe el modelo: la vista previa con las herramientas (POST /agents/prompt), el protocolo del catalogo
(GET /variables/catalog) y las herramientas de cada conversacion (Progress.model_tools, GET /calls/{id})."""
import pytest
from cryptography.fernet import Fernet

from app.agents.templates import reference_data
from app.config import settings
from app.conversation.models import AgentTurn, ConversationState
from app.conversation.suggested import CHANNEL_INSTRUCTIONS
from app.llm import platform_tools, protocol
from app.llm.anthropic_client import OPENING
from app.llm.prompt import (
    ANALYSIS_RESULT_OMITTED,
    ANALYSIS_TOOL_LINE,
    TRUNCATED,
    VOICE_NOTE_TAG,
    handoff_result,
    send_media_result,
)
from app.services.handoff import SUMMARY_FORMAT
from app.tools import media as tool_media
from app.tools.conversation import not_found
from app.tools.schema import MEDIA_NOTE, RESULT_NOTE
from app.voice import dtmf

from .test_api import (  # noqa: F401  (admin: fixture)
    V1,
    admin,
    client_user,
    make_agent,
    make_client,
)

SECRET = "token-secreto-123456"


@pytest.fixture(autouse=True)
def token_key(monkeypatch):
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())


def reservar_tool() -> dict:
    """Con un valor fijo y un secreto: ninguno de los dos llega al modelo."""
    return {"slug": "reservar_turno", "type": "http", "definition": {
        "description": "Reserva un turno libre.",
        "http": {"method": "POST", "url": "https://api.acme.com/reservas",
                 "auth": {"type": "bearer", "secret": "MOCK_TOKEN"},
                 "body": {"type": "object", "required": ["fecha"], "properties": {
                     "sucursal": {"type": "string", "value": "sucursal-fija"},
                     "fecha": {"type": "string", "description": "AAAA-MM-DD"}}}}}}


def setup_agent(admin, slug="acme") -> tuple[dict, dict]:  # noqa: F811
    """Cliente con la herramienta, un area activa (sin plantilla de WhatsApp) y un agente que usa las dos."""
    c = make_client(admin, slug, max_tools=None)
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=reservar_tool()).status_code == 201
    area = admin.post(f"{V1}/handoff-areas", params={"client_id": c["id"]},
                      json={"name": "Ventas", "description": "Precios"})
    assert area.status_code == 201, area.text
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Turnos", "slug": "turnos",
                                             "definition": reference_data("demo_booking")}).json()
    admin.post(f"{V1}/agents/{agent['id']}/secrets", json={"name": "MOCK_TOKEN", "value": SECRET})
    definition = {**agent["definition"], "tools": [{"tool": "reservar_turno"}],
                  "handoff": {"areas": [{"area_id": area.json()["id"], "when": "Quiere precios"}]}}
    r = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": definition})
    assert r.status_code == 200, r.text
    return c, r.json()


def preview(who, definition: dict, **body) -> dict:
    r = who.post(f"{V1}/agents/prompt", json={"definition": definition, **body})
    assert r.status_code == 200, r.text
    return r.json()


def names(out: dict) -> list[tuple[str, str]]:
    return [(t["name"], t["origin"]) for t in out["tools"]]


def test_preview_with_the_agent_has_its_tools_and_areas(api, admin):  # noqa: F811
    _, agent = setup_agent(admin)
    d = {**agent["definition"], "turn_attention": {"enabled": True, "repeat_last_reply": True}}
    voice = preview(admin, d, agent_id=agent["id"])
    assert names(voice) == [("end_call", "platform"), ("repeat_last_reply", "platform"),
                            ("transfer_call", "platform"), ("reservar_turno", "client")]
    transfer = voice["tools"][2]
    assert "Ventas (Quiere precios)" in transfer["description"]
    assert transfer["parameters"]["properties"]["area"]["enum"] == ["Ventas"]
    tool = voice["tools"][3]
    assert tool["description"] == f"Reserva un turno libre. {RESULT_NOTE}"
    assert set(tool["parameters"]["properties"]) == {"fecha"}
    # Lo que ve el modelo y nada mas: ni el secreto, ni el valor fijo, ni la URL.
    r = admin.post(f"{V1}/agents/prompt", json={"definition": d, "agent_id": agent["id"]})
    assert SECRET not in r.text and "sucursal-fija" not in r.text and "api.acme.com" not in r.text
    # WhatsApp: el area no tiene plantilla, no deriva; repeat_last_reply es solo de voz.
    whatsapp = preview(admin, d, agent_id=agent["id"], channel="whatsapp")
    assert names(whatsapp) == [("end_call", "platform"), ("reservar_turno", "client")]
    # Chat web: no deriva, y el system lleva sus instrucciones.
    webchat = preview(admin, d, agent_id=agent["id"], channel="webchat")
    assert names(webchat) == [("end_call", "platform"), ("reservar_turno", "client")]
    assert webchat["system"].startswith(CHANNEL_INSTRUCTIONS["webchat"] + "\n\n")


def test_preview_media_note_follows_the_channel(api, admin):  # noqa: F811
    """La nota de medios de una herramienta solo va en los canales que muestran imagenes y videos."""
    c = make_client(admin, max_tools=None)
    tool = {"slug": "fotos", "type": "http", "definition": {
        "description": "Trae fotos.", "http": {"url": "https://api.acme.com/fotos"},
        "media": {"items": "fotos", "url": "url"}}}
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Fotos", "slug": "fotos",
                                             "definition": reference_data("demo_booking")}).json()
    definition = {**agent["definition"], "tools": [{"tool": "fotos"}]}
    r = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": definition})
    assert r.status_code == 200, r.text
    voice = preview(admin, r.json()["definition"], agent_id=agent["id"])
    whatsapp = preview(admin, r.json()["definition"], agent_id=agent["id"], channel="whatsapp")
    assert voice["tools"][-1]["description"] == f"Trae fotos. {RESULT_NOTE}"
    assert whatsapp["tools"][-1]["description"] == f"Trae fotos. {RESULT_NOTE} {MEDIA_NOTE}"


def test_preview_without_the_agent_has_only_platform_tools(api, admin):  # noqa: F811
    _, agent = setup_agent(admin)
    out = preview(admin, agent["definition"])
    # Sin cuenta: sin herramientas del cliente ni areas (transfer_call).
    assert names(out) == [("end_call", "platform")]
    assert out["tools"][0]["parameters"]["properties"]["motivo"]["enum"] == ["terminada", "fuera_de_tema"]


def test_preview_shows_search_knowledge_with_the_agent_bases(api, admin):  # noqa: F811
    """Con knowledge y bases del agente, search_knowledge aparece (origen plataforma); sin knowledge, no."""
    from app.models import KnowledgeBase
    c = make_client(admin, max_knowledge_entries=10)
    with api.sessions() as s:
        s.add(KnowledgeBase(client_id=c["id"], slug="precios", name="Precios", description="Precios y horarios"))
        s.commit()
    agent = make_agent(admin, c)
    definition = {**agent["definition"], "knowledge": {"bases": ["precios"]}}
    out = preview(admin, definition, agent_id=agent["id"])
    assert names(out) == [("end_call", "platform"), ("search_knowledge", "platform")]
    assert "buscá en la base de conocimiento" in out["tools"][1]["description"]
    assert "Precios (Precios y horarios)" in out["tools"][1]["description"]
    # Sin knowledge (o sin bases): lo de siempre.
    assert names(preview(admin, agent["definition"], agent_id=agent["id"])) == [("end_call", "platform")]


def test_preview_with_another_clients_agent_is_404(api, admin):  # noqa: F811
    _, agent = setup_agent(admin)
    other = make_client(admin, "otro")
    user = client_user(api, admin, other, email="bea@otro.com")
    r = user.post(f"{V1}/agents/prompt", json={"definition": agent["definition"], "agent_id": agent["id"]})
    assert r.status_code == 404 and "reservar_turno" not in r.text
    assert user.post(f"{V1}/agents/prompt", json={"definition": agent["definition"]}).status_code == 200


def test_preview_of_your_own_agent_has_only_platform_tools(api, admin):  # noqa: F811
    _, agent = setup_agent(admin)
    d = {**agent["definition"], "external": {"connection": "c", "system": "Sos el agente de Acme."}}
    d.pop("tools")      # con tu propio agente, las herramientas son las del cliente en su endpoint
    out = preview(admin, d, agent_id=agent["id"])
    assert out["system"] == "Sos el agente de Acme."
    assert names(out) == [("end_call", "platform"), ("transfer_call", "platform")]


def test_the_origin_comes_from_the_position_not_the_name():
    """El origen sale de la posicion: una herramienta del cliente con el nombre de una de plataforma (ej. una
    guardada antes de que `repeat_last_reply` fuera reservado) sigue siendo del cliente."""
    state = ConversationState(conversation_id="c", agent_id="a", channel="whatsapp", fields={})
    own = {"type": "function", "function": {"name": "repeat_last_reply", "description": "Mia.", "parameters": {}}}
    out = platform_tools.model_tools(state, None, [own])
    assert [(t["name"], t["origin"]) for t in out] == [("end_call", "platform"), ("repeat_last_reply", "client")]
    assert platform_tools.offered(state, None, [own]) == [platform_tools.end_call_tool(), own]


def test_each_protocol_entry_comes_from_its_constant():
    entries = {e["key"]: e for e in protocol.entries()}
    assert entries["voice_note_tag"]["text"] == VOICE_NOTE_TAG
    assert entries["dtmf"]["text"] == dtmf.text("<teclas>")
    assert entries["anthropic_opening"]["text"] == OPENING
    assert entries["tool_result_note"]["text"] == RESULT_NOTE
    assert entries["media_note"]["text"] == MEDIA_NOTE
    assert entries["media_sent"]["text"] == tool_media.STATE_SENT
    assert entries["media_channel"]["text"] == tool_media.STATE_CHANNEL
    assert entries["media_failed"]["text"] == tool_media.failed("<motivo>")
    assert entries["tool_not_found"]["text"] == not_found("<nombre>")
    assert entries["truncated"]["text"] == TRUNCATED
    assert entries["handoff_result"]["text"] == handoff_result("<área>")
    assert entries["send_media_result"]["text"] == send_media_result(
        [{"id": "<id>", "estado": "enviado"}, {"id": "<id>", "estado": "<motivo>"}])
    assert entries["knowledge_media_not_offered"]["text"] == "no salió de una búsqueda de esta conversación"
    assert entries["knowledge_media_not_available"]["text"] == "no disponible"
    assert entries["knowledge_base_unknown"]["text"] == platform_tools.knowledge_error(
        platform_tools.KNOWLEDGE_BASE_UNKNOWN)
    assert entries["knowledge_search_failed"]["text"] == platform_tools.knowledge_error(
        platform_tools.KNOWLEDGE_SEARCH_FAILED)
    assert entries["handoff_summary_format"]["text"] == SUMMARY_FORMAT
    assert entries["analysis_tool_line"]["text"] == ANALYSIS_TOOL_LINE.format(
        name="<herramienta>", arguments="<argumentos en JSON>", result="<resultado>")
    assert entries["analysis_tool_omitted"]["text"] == ANALYSIS_RESULT_OMITTED
    request = entries["analysis_request"]["text"]
    assert request.startswith("AGENTE: <nombre del agente>.") and "\n\nKNOWN FIELDS:\n" in request
    assert "<la conversación: un mensaje o una herramienta por línea>" in request
    for e in entries.values():
        assert e["label"] and set(e["channels"]) <= {"voice", "whatsapp", "webchat"}


def test_the_conversation_keeps_the_tools_of_its_last_turn(api, admin):  # noqa: F811
    _, agent = setup_agent(admin)
    out = admin.post(f"{V1}/conversations", json={"agent_id": agent["id"]}).json()
    cid = out["conversation_id"]
    assert api.engine.store.get(cid).progress.model_tools is None
    api.llm.turns += [AgentTurn(assistant_message="Te ayudo con eso.")]
    assert admin.post(f"{V1}/conversations/{cid}/turns", json={"message": "Hola"}).status_code == 200
    state = api.engine.store.get(cid)
    # Por texto no hay areas (las fija el worker de voz): la de la plataforma y la del cliente.
    assert [(t["name"], t["origin"]) for t in state.progress.model_tools] == [
        ("end_call", "platform"), ("reservar_turno", "client")]
    detail = admin.get(f"{V1}/calls/{cid}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["model_tools"] == state.progress.model_tools
    assert SECRET not in detail.text and "sucursal-fija" not in detail.text
