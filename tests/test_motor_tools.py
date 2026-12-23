"""Herramientas del cliente en el motor (docs/features/HERRAMIENTAS.md): function calling nativo (streaming, vueltas,
tope por turno, frases de voz, confirmacion en la descripcion, vars, traza). El LLM es un cliente OpenAI falso
con respuestas grabadas; la herramienta llama de verdad a la API falsa."""
import json
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.agents.definitions import DbDefinitions
from app.agents.templates import reference_data
from app.config import settings
from app.conversation.engine import ConversationEngine
from app.conversation.store import ConversationStore
from app.llm.client import LLMClient
from app.llm.spec import env_spec
from app.models import KnowledgeBase, KnowledgeEntry
from app.tools import schema as S
from scripts.tools import mock_api
from sqlalchemy import select

from .test_api import V1, admin, make_client  # noqa: F401  (admin: fixture)
from .test_llm_anthropic import client_with
from .tools_mock import mock_api_url, mock_server  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def token_key(monkeypatch):
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())


def chunk(content=None, tool_calls=None):
    delta = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=None, reasoning=None)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


def tc(index, id=None, name=None, arguments=None):
    return SimpleNamespace(index=index, id=id, function=SimpleNamespace(name=name, arguments=arguments))


class Script:
    """Respuestas en orden: ("texto", [(nombre, argumentos), ...])."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    async def create(self, **request):
        self.requests.append(json.loads(json.dumps(request, default=str)))
        text, calls = self.replies.pop(0)
        chunks = []
        for i in range(0, len(text), 7):
            chunks.append(chunk(content=text[i:i + 7]))
        for n, (name, args) in enumerate(calls):
            raw = json.dumps(args, ensure_ascii=False)
            chunks.append(chunk(tool_calls=[tc(n, id=f"call_{n}", name=name, arguments=raw[:5])]))
            chunks.append(chunk(tool_calls=[tc(n, arguments=raw[5:])]))
        if not request.get("stream"):
            message = SimpleNamespace(content=text, reasoning_content=None, tool_calls=[
                SimpleNamespace(id=f"call_{n}", function=SimpleNamespace(name=name, arguments=json.dumps(args)))
                for n, (name, args) in enumerate(calls)] or None)
            return SimpleNamespace(choices=[SimpleNamespace(message=message)])

        async def stream():
            for c in chunks:
                yield c
        return stream()


def llm_with(script: Script) -> LLMClient:
    llm = LLMClient(env_spec())
    llm.client = SimpleNamespace(chat=SimpleNamespace(completions=script))
    llm.derive = lambda **kw: llm           # el resolver deriva uno por agente: que siga siendo el falso
    return llm


def turnos_tool(base, **extra):
    return {"slug": "consultar_turnos", "type": "http", "definition": {
        "description": "Busca turnos libres de una sucursal para una fecha.",
        "messages": {"start": "Dame un segundo que me fijo."},
        "assign": [{"var": "sucursal_nombre", "path": "sucursal.nombre"}],
        "http": {"method": "GET", "url": base + "/sucursales/{sucursal}/turnos",
                 "path": {"sucursal": {"type": "string", "enum": ["centro", "norte"], "description": "Sucursal"}},
                 "query": {"fecha": {"type": "string", "description": "AAAA-MM-DD", "required": True}},
                 "auth": {"type": "bearer", "secret": "MOCK_TOKEN"}}, **extra}}


def reservar_tool(base):
    return {"slug": "reservar_turno", "type": "http", "definition": {
        "description": "Reserva un turno libre. Pedí confirmación antes.", "confirm": True,
        "http": {"method": "POST", "url": base + "/reservas", "auth": {"type": "bearer", "secret": "MOCK_TOKEN"},
                 "body": {"type": "object", "required": ["fecha", "hora", "nombre"], "properties": {
                     "sucursal": {"type": "string", "value": "centro"},
                     "fecha": {"type": "string", "description": "AAAA-MM-DD"},
                     "hora": {"type": "string", "description": "HH:MM"},
                     "nombre": {"type": "string", "description": "Nombre de la persona"}}}}}}


def setup(api, admin, base, script, tools=("consultar_turnos",), turnos_extra=None, llm=None, **definition_extra):
    c = make_client(admin, max_tools=None)
    for t in (turnos_tool(base, **(turnos_extra or {})), reservar_tool(base)):
        assert admin.post(f"{V1}/clients/{c['id']}/tools", json=t).status_code == 201
    definition = reference_data("demo_booking")
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Turnos", "slug": "turnos",
                                             "definition": definition}).json()
    admin.post(f"{V1}/agents/{agent['id']}/secrets", json={"name": "MOCK_TOKEN", "value": mock_api.TOKEN})
    r = admin.put(f"{V1}/agents/{agent['id']}/definition",
                  json={"definition": {**agent["definition"], "tools": [{"tool": t} for t in tools],
                                       **definition_extra}})
    assert r.status_code == 200, r.text
    engine = ConversationEngine(llm or llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(agent["id"], c["id"])
    return engine, state.conversation_id


async def test_classic_calls_the_tool_and_answers_with_the_result(api, admin, mock_api_url):
    script = Script(("", [("consultar_turnos", {"sucursal": "centro", "fecha": "2026-11-05"})]),
                    ("Tengo libre a las 10, 11:30 y 16.", []))
    engine, cid = setup(api, admin, mock_api_url, script)
    said = []
    state, turn = await engine.process_turn(cid, "¿Tienen turno el 5 de noviembre en el centro?", on_message=said.append)
    # La frase de inicio suena mientras se ejecuta, y despues la respuesta con el dato.
    assert said[0] == "Dame un segundo que me fijo."
    assert "".join(said[1:]) == "Tengo libre a las 10, 11:30 y 16."
    assert turn.assistant_message == "Tengo libre a las 10, 11:30 y 16."
    first, second = script.requests
    # Las de la plataforma (end_call) y las del cliente, en el mismo pedido.
    assert [t["function"]["name"] for t in first["tools"]] == ["end_call", "consultar_turnos"]
    assert first["tool_choice"] == "auto"
    # La conversacion registra lo que se mando (Progress.model_tools), con el origen de cada una.
    assert [{k: t[k] for k in ("name", "description", "parameters")} for t in state.progress.model_tools] == [
        t["function"] for t in first["tools"]]
    assert [t["origin"] for t in state.progress.model_tools] == ["platform", "client"]
    tool_msg = second["messages"][-1]
    assert tool_msg["role"] == "tool" and tool_msg["tool_call_id"] == "call_0"
    assert json.loads(tool_msg["content"])["data"]["turnos"] == ["10:00", "11:30", "16:00"]
    assert second["messages"][-2]["tool_calls"][0]["function"]["name"] == "consultar_turnos"
    assert mock_api.RECEIVED[-1]["query"] == {"fecha": "2026-11-05"}
    # Traza: el turno y la herramienta (sin el token); vars para las siguientes.
    trace = state.messages[-1].llm
    assert [t["kind"] for t in trace] == ["turno", "herramienta"]
    assert trace[1]["tool"]["slug"] == "consultar_turnos" and trace[1]["tool"]["ok"] is True
    assert mock_api.TOKEN not in json.dumps(trace)
    # Con las declaradas por el agente (nombre y motivo, vacias por defecto).
    assert state.progress.variables == {"nombre": "", "motivo": "", "sucursal_nombre": "Sucursal Centro"}
    assert state.progress.variable_sources["sucursal_nombre"] == "tool:consultar_turnos"


async def test_media_tool_in_voice_does_not_download(api, admin, mock_api_url):
    """Sin sumidero (voz y workflows) el medio se lista con el estado del canal y no se descarga."""
    c = make_client(admin, max_tools=None)
    tool = {"slug": "fotos", "type": "http", "definition": {
        "description": "Trae fotos.", "http": {"method": "GET", "url": mock_api_url + "/media/casos/foto"},
        "media": {"items": "fotos", "url": "archivo.url", "caption": "descripcion"}}}
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Fotos", "slug": "fotos_agent",
                                             "definition": reference_data("demo_booking")}).json()
    r = admin.put(f"{V1}/agents/{agent['id']}/definition",
                  json={"definition": {**agent["definition"], "tools": [{"tool": "fotos"}]}})
    assert r.status_code == 200, r.text
    script = Script(("", [("fotos", {})]), ("Listo.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    initial, _ = engine.start_conversation(agent["id"], c["id"])      # canal voz por defecto
    state, _ = await engine.process_turn(initial.conversation_id, "fotos", on_message=lambda t: None)
    fotos = {t["function"]["name"]: t["function"]["description"] for t in script.requests[0]["tools"]}["fotos"]
    assert fotos == f"Trae fotos. {S.RESULT_NOTE}" and S.MEDIA_NOTE not in fotos
    payload = json.loads(script.requests[1]["messages"][-1]["content"])
    assert payload["media"][0]["estado"] == "este canal no muestra imágenes ni videos"
    assert mock_api_url + "/media/foto" not in script.requests[1]["messages"][-1]["content"]
    assert [r["path"] for r in mock_api.RECEIVED] == ["/media/casos/foto"]
    trace = [t for t in state.messages[-1].llm if t["kind"] == "herramienta"][0]
    assert trace["tool"]["media"][0]["host"] == "127.0.0.1"
    assert mock_api_url + "/media/foto" not in json.dumps(state.messages[-1].llm)


async def test_media_note_in_whatsapp_and_not_in_voice(api, admin, mock_api_url):
    """La nota de medios va solo en los canales que muestran medios (WhatsApp y chat web), no en voz."""
    c = make_client(admin, max_tools=None)
    tool = {"slug": "fotos", "type": "http", "definition": {
        "description": "Trae fotos.", "http": {"method": "GET", "url": mock_api_url + "/media/casos/foto"},
        "media": {"items": "fotos", "url": "archivo.url", "caption": "descripcion"}}}
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Fotos", "slug": "fotos_agent",
                                             "definition": reference_data("demo_booking")}).json()
    r = admin.put(f"{V1}/agents/{agent['id']}/definition",
                  json={"definition": {**agent["definition"], "tools": [{"tool": "fotos"}]}})
    assert r.status_code == 200, r.text
    for channel, note in (("voice", False), ("whatsapp", True)):
        script = Script(("Listo.", []))
        engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
        initial, _ = engine.start_conversation(agent["id"], c["id"], channel=channel, opening=False)
        await engine.process_turn(initial.conversation_id, "hola", on_message=lambda t: None)
        desc = {t["function"]["name"]: t["function"]["description"] for t in script.requests[0]["tools"]}["fotos"]
        assert (S.MEDIA_NOTE in desc) is note
        assert desc == f"Trae fotos. {S.RESULT_NOTE}" + (f" {S.MEDIA_NOTE}" if note else "")


async def test_turn_tools_reserves_carried_media_from_the_undone_turn(api, admin, mock_api_url):
    """El turno rehecho arranca con los cupos de los medios que trae el turno deshecho (tope de 5 entre ambos)."""
    script = Script(("Listo.", []))
    engine, cid = setup(api, admin, mock_api_url, script)
    state = engine.store.get(cid)
    state.progress.carry_media = ["m1", "m2"]
    turn = engine.tools.turn(engine.workflow(state), state, None)
    assert turn is not None and turn.reserve_media(5) == 3


async def test_replayed_media_turn_reuses_carry_and_sends_all_five(api, admin, mock_api_url):
    """Carry [A,B,C] y la herramienta devuelve [A,B,C,D,E]: los cinco quedan "se envía", salen una vez y no
    se duplican filas; con carry de 5 y la misma lista tampoco queda ninguno con tope."""
    from urllib.parse import urlencode

    from sqlalchemy import select

    from app.models import ConversationMedia
    from app.tools.media import STATE_SENT

    c = make_client(admin, max_tools=None)
    three = ",".join(f"{mock_api_url}/media/color/{n}" for n in (1, 2, 3))
    five = ",".join(f"{mock_api_url}/media/color/{n}" for n in (1, 2, 3, 4, 5))
    for slug, urls in (("fotos3", three), ("fotos5", five)):
        tool = {"slug": slug, "type": "http", "definition": {
            "description": "Trae fotos.",
            "http": {"method": "GET", "url": mock_api_url + "/media/items?" + urlencode({"urls": urls})},
            "media": {"items": "fotos", "url": "archivo.url", "caption": "descripcion"}}}
        assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Fotos", "slug": "fotos_agent",
                                             "definition": reference_data("demo_booking")}).json()
    r = admin.put(f"{V1}/agents/{agent['id']}/definition",
                  json={"definition": {**agent["definition"],
                                       "tools": [{"tool": "fotos3"}, {"tool": "fotos5"}]}})
    assert r.status_code == 200, r.text
    script = Script(("", [("fotos3", {})]), ("Te paso tres.", []),
                    ("", [("fotos5", {})]), ("Listo.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    initial, _ = engine.start_conversation(agent["id"], c["id"], channel="webchat", opening=False)
    cid = initial.conversation_id
    state, _ = await engine.process_turn(cid, "fotos", on_message=lambda t: None)
    carry = list(state.messages[-1].media)
    assert len(carry) == 3
    assert engine.retract_last_turn(cid)
    assert engine.store.get(cid).progress.carry_media == carry

    state, _ = await engine.process_turn(cid, "fotos de nuevo", on_message=lambda t: None)
    payload = json.loads(script.requests[-1]["messages"][-1]["content"])
    assert [m["estado"] for m in payload["media"]] == [STATE_SENT] * 5
    media = state.messages[-1].media
    assert media[:3] == carry and len(media) == 5 and len(set(media)) == 5
    with api.sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert len(rows) == 5 and {row.status for row in rows} == {"ok"}
    assert len({row.sha256 for row in rows}) == 5

    # Con los 5 ya en carry, el mismo resultado no queda con tope ni "no se pudo".
    assert engine.retract_last_turn(cid)
    assert len(engine.store.get(cid).progress.carry_media) == 5
    script.replies.extend([("", [("fotos5", {})]), ("Listo.", [])])
    state, _ = await engine.process_turn(cid, "otra vez", on_message=lambda t: None)
    payload = json.loads(script.requests[-1]["messages"][-1]["content"])
    assert [m["estado"] for m in payload["media"]] == [STATE_SENT] * 5
    assert state.messages[-1].media == media


async def test_media_tool_in_webchat_saves_media_and_message_has_ids(api, admin, mock_api_url):
    """En el chat web (y WhatsApp) el sumidero guarda el medio del cliente y la respuesta lleva sus ids."""
    from app.models import ConversationMedia
    from app.services import media_store
    from sqlalchemy import select

    c = make_client(admin, max_tools=None)
    tool = {"slug": "fotos", "type": "http", "definition": {
        "description": "Trae fotos.", "http": {"method": "GET", "url": mock_api_url + "/media/casos/foto"},
        "media": {"items": "fotos", "url": "archivo.url", "caption": "descripcion"}}}
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Fotos", "slug": "fotos_agent",
                                             "definition": reference_data("demo_booking")}).json()
    r = admin.put(f"{V1}/agents/{agent['id']}/definition",
                  json={"definition": {**agent["definition"], "tools": [{"tool": "fotos"}]}})
    assert r.status_code == 200, r.text
    script = Script(("", [("fotos", {})]), ("Listo.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    initial, _ = engine.start_conversation(agent["id"], c["id"], channel="webchat", opening=False)
    state, turn = await engine.process_turn(initial.conversation_id, "fotos", on_message=lambda t: None)
    fotos = {t["function"]["name"]: t["function"]["description"] for t in script.requests[0]["tools"]}["fotos"]
    assert fotos.endswith(f"{S.RESULT_NOTE} {S.MEDIA_NOTE}")
    payload = json.loads(script.requests[1]["messages"][-1]["content"])
    assert payload["media"][0]["estado"] == "se envía con tu respuesta"
    ids = state.messages[-1].media
    assert ids and turn.media == ids
    with api.sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
        assert len(rows) == 1 and rows[0].id == ids[0]
        row = rows[0]
        assert (row.client_id, row.conversation_id, row.turn) == (c["id"], initial.conversation_id, 1)
        assert (row.tool_slug, row.tool_revision, row.status) == ("fotos", 1, "ok")
        assert media_store.path_of(row).is_file()
        assert media_store.used_bytes(s, c["id"]) == row.bytes


async def test_media_turn_cap_is_five_across_parallel_calls(api, admin, mock_api_url):
    """El tope de 5 es del turno entre todas las llamadas (corren en paralelo): el resto queda rechazado."""
    from urllib.parse import urlencode

    from app.models import ConversationMedia
    from app.tools.media import REASON_LIMIT
    from sqlalchemy import select

    c = make_client(admin, max_tools=None)
    url = mock_api_url + "/media/items?" + urlencode({"nombres": "foto,foto,foto,foto"})
    tool = {"slug": "fotos", "type": "http", "definition": {
        "description": "Trae fotos.", "http": {"method": "GET", "url": url},
        "media": {"items": "fotos", "url": "archivo.url", "caption": "descripcion"}}}
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Fotos", "slug": "fotos_agent",
                                             "definition": reference_data("demo_booking")}).json()
    r = admin.put(f"{V1}/agents/{agent['id']}/definition",
                  json={"definition": {**agent["definition"], "tools": [{"tool": "fotos"}]}})
    assert r.status_code == 200, r.text
    script = Script(("", [("fotos", {}), ("fotos", {})]), ("Listo.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    initial, _ = engine.start_conversation(agent["id"], c["id"], channel="webchat", opening=False)
    state, _ = await engine.process_turn(initial.conversation_id, "fotos", on_message=lambda t: None)
    assert len(state.messages[-1].media) == 5
    with api.sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert len([r for r in rows if r.status == "ok"]) == 5
    rejected = [r for r in rows if r.status == "rechazado"]
    assert len(rejected) == 3 and {r.reason for r in rejected} == {REASON_LIMIT}


async def test_the_model_speaking_first_skips_the_start_phrase(api, admin, mock_api_url):
    script = Script(("Ya me fijo. ", [("consultar_turnos", {"sucursal": "norte", "fecha": "2026-11-05"})]),
                    ("A las 15.", []))
    engine, cid = setup(api, admin, mock_api_url, script)
    said = []
    _, turn = await engine.process_turn(cid, "¿Y en el norte?", on_message=said.append)
    assert "Dame un segundo" not in "".join(said) and turn.assistant_message == "Ya me fijo. A las 15."


async def test_round_cap_ends_the_turn_with_the_limit_message(api, admin, mock_api_url):
    """Al llegar a tool_settings.max_calls_per_turn el turno termina con limit_message (dicho por la
    plataforma), sin otra vuelta forzada al modelo."""
    call = ("", [("consultar_turnos", {"sucursal": "centro", "fecha": "2026-11-06"})])
    script = Script(call, call, call)
    engine, cid = setup(api, admin, mock_api_url, script,
                        tool_settings={"max_calls_per_turn": 2, "limit_message": "No pude con eso."})
    said = []
    state, turn = await engine.process_turn(cid, "turnos", on_message=said.append)
    assert len(script.requests) == 3 and all(r["tool_choice"] == "auto" for r in script.requests)
    assert len([r for r in mock_api.RECEIVED if r["path"].endswith("/turnos")]) == 2
    assert said[-1] == "No pude con eso." and turn.assistant_message == "No pude con eso."
    assert turn.status == "active"
    control = [t for t in state.messages[-1].llm if t["kind"] == "control"]
    assert control and control[0]["input"] == "consultar_turnos" and "2 vueltas" in control[0]["output"]


async def test_confirm_only_goes_in_the_description_and_the_call_runs(api, admin, mock_api_url):
    """Sin confirmacion de plataforma: confirm agrega una frase a la descripcion y, si el modelo la llama, se
    ejecuta en el momento (el modelo decide cuando)."""
    args = {"fecha": "2026-11-05", "hora": "11:30", "nombre": "Ana"}
    script = Script(("", [("reservar_turno", args)]), ("Listo, quedó reservado.", []))
    engine, cid = setup(api, admin, mock_api_url, script, tools=("consultar_turnos", "reservar_turno"))
    state, turn = await engine.process_turn(cid, "Sí, reservame el de las 11:30, soy Ana.", on_message=lambda t: None)
    tools = {t["function"]["name"]: t["function"]["description"] for t in script.requests[0]["tools"]}
    assert "confirmá con la persona" in tools["reservar_turno"]
    assert "confirmá con la persona" not in tools["consultar_turnos"]
    assert all('{"ok": true, "data": ...}' in tools[n] for n in ("reservar_turno", "consultar_turnos"))
    assert [r["path"] for r in mock_api.RECEIVED] == ["/reservas"]
    assert json.loads(script.requests[1]["messages"][-1]["content"])["data"]["estado"] == "confirmada"
    assert turn.assistant_message == "Listo, quedó reservado."


async def test_same_call_twice_in_a_turn_runs_twice(api, admin, mock_api_url):
    """Sin cache por turno: dos llamadas iguales se ejecutan las dos (protege el Idempotency-Key)."""
    call = ("", [("consultar_turnos", {"sucursal": "centro", "fecha": "2026-11-05"})])
    script = Script(call, call, ("A las 10.", []))
    engine, cid = setup(api, admin, mock_api_url, script)
    await engine.process_turn(cid, "turnos", on_message=lambda t: None)
    assert len([r for r in mock_api.RECEIVED if r["path"].endswith("/turnos")]) == 2


async def test_failed_tool_phrase_is_said_by_the_platform(api, admin, mock_api_url):
    """messages.failed la dice la plataforma por el TTS; el modelo recibe solo el error."""
    script = Script(("", [("consultar_turnos", {"sucursal": "centro", "fecha": "2026-11-05"})]),
                    ("Probemos más tarde.", []))
    engine, cid = setup(api, admin, mock_api_url, script, turnos_extra={
        "messages": {"start": "Dame un segundo que me fijo.", "failed": "No pude consultar los turnos."}})
    with api.sessions() as s:
        from app.models import AgentSecret
        s.query(AgentSecret).delete()
        s.commit()
    engine.tools._secrets.clear()
    said = []
    await engine.process_turn(cid, "¿Turnos?", on_message=said.append)
    result = json.loads(script.requests[1]["messages"][-1]["content"])
    assert result["ok"] is False and "MOCK_TOKEN" in result["error"]
    assert "No pude consultar los turnos." not in json.dumps(result, ensure_ascii=False)
    assert said[:2] == ["Dame un segundo que me fijo.", "No pude consultar los turnos."]


async def test_without_customer_tools_only_the_platform_ones_go(api, admin, mock_api_url):
    script = Script(("Hola.", []))
    engine, cid = setup(api, admin, mock_api_url, script, tools=())
    await engine.process_turn(cid, "hola", on_message=lambda t: None)
    assert [t["function"]["name"] for t in script.requests[0]["tools"]] == ["end_call"]


# ---------- Herramientas de la plataforma en el tope de vueltas, en los dos clientes ----------

class Block(SimpleNamespace):
    """Un bloque de la respuesta de Anthropic: el cliente lo reenvia con model_dump al pedir otra vuelta."""

    def model_dump(self, **kw):
        return dict(vars(self))


def anthropic_reply(text, calls):
    content = [Block(type="text", text=text)] if text else []
    content += [Block(type="tool_use", id=f"toolu_{i}", name=name, input=args) for i, (name, args) in enumerate(calls)]
    return SimpleNamespace(stop_reason="tool_use" if calls else "end_turn", content=content)


def openai_llm(replies):
    return llm_with(Script(*replies))


def anthropic_llm(replies):
    llm, _ = client_with(*[anthropic_reply(text, calls) for text, calls in replies])
    llm.derive = lambda **kw: llm
    return llm


TURNOS = ("consultar_turnos", {"sucursal": "centro", "fecha": "2026-11-06"})
AREA = {"id": "a1", "name": "Guardia", "when": "", "schedule": None, "schedule_text": "siempre"}


def at_the_cap(api, admin, base, make_llm, last_calls, areas=(AREA,)):
    """Una vuelta con la herramienta, y al llegar al tope (1) la herramienta junto con last_calls."""
    engine, cid = setup(api, admin, base, None, llm=make_llm([("", [TURNOS]), ("", [TURNOS, *last_calls])]),
                        tool_settings={"max_calls_per_turn": 1, "limit_message": "No pude con eso."})
    state = engine.store.get(cid)
    state.progress.handoff_areas = list(areas)
    engine.store.save(state)
    return engine, cid


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_transfer_call_at_the_cap_hands_off_and_says_the_limit_message(api, admin, mock_api_url, make_llm):
    engine, cid = at_the_cap(api, admin, mock_api_url, make_llm, [("transfer_call", {"area": "Guardia"})])
    said = []
    state, turn = await engine.process_turn(cid, "es una emergencia", on_message=said.append)
    assert turn.handoff == "Guardia" and turn.status == "active"
    assert said[-1] == "No pude con eso." and turn.assistant_message == "No pude con eso."
    # La herramienta de la vuelta del tope no se ejecuta, como sin derivacion.
    assert len([r for r in mock_api.RECEIVED if r["path"].endswith("/turnos")]) == 1
    control = [t for t in state.messages[-1].llm if t["kind"] == "control"]
    assert control and control[0]["input"] == "consultar_turnos"


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_end_call_at_the_cap_does_not_hang_up(api, admin, mock_api_url, make_llm):
    engine, cid = at_the_cap(api, admin, mock_api_url, make_llm, [("end_call", {"motivo": "terminada"})])
    said = []
    state, turn = await engine.process_turn(cid, "gracias", on_message=said.append)
    assert turn.status == "active" and state.status == "active" and turn.handoff is None
    assert said[-1] == "No pude con eso."


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_end_call_and_transfer_call_at_the_cap_hand_off(api, admin, mock_api_url, make_llm):
    """En el tope end_call no corta, asi que no le gana a la derivacion."""
    engine, cid = at_the_cap(api, admin, mock_api_url, make_llm,
                             [("end_call", {"motivo": "terminada"}), ("transfer_call", {"area": "Guardia"})])
    _, turn = await engine.process_turn(cid, "es una emergencia", on_message=lambda t: None)
    assert turn.handoff == "Guardia" and turn.status == "active"


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_transfer_call_at_the_cap_without_areas_does_not_hand_off(api, admin, mock_api_url, make_llm):
    engine, cid = at_the_cap(api, admin, mock_api_url, make_llm, [("transfer_call", {"area": "Guardia"})], areas=())
    _, turn = await engine.process_turn(cid, "es una emergencia", on_message=lambda t: None)
    assert turn.handoff is None and turn.assistant_message == "No pude con eso."


# ---------- Historial: el turno siguiente ve la herramienta y su resultado ----------

def requests_of(llm) -> list[dict]:
    """Los pedidos del LLM, en orden, como los guarda el falso de cada cliente."""
    if hasattr(llm.client, "messages"):      # Anthropic: FakeMessages.create(**params)
        return [c["messages"] for c in llm.client.messages.calls]
    return [r["messages"] for r in llm.client.chat.completions.requests]


def exchange(messages: list[dict]) -> tuple[list[tuple[str, str]], list[str]]:
    """Las llamadas a herramientas (id, nombre) y los resultados de un pedido, en los dos formatos."""
    calls, results = [], []
    for m in messages:
        for c in m.get("tool_calls") or []:
            calls.append((c["id"], c["function"]["name"]))
        if m.get("role") == "tool":
            results.append(m["content"])
        for b in m["content"] if isinstance(m["content"], list) else []:      # Anthropic: bloques
            if b.get("type") == "tool_use":
                calls.append((b["id"], b["name"]))
            elif b.get("type") == "tool_result":
                results.append(b["content"])
    return calls, results


async def test_the_extraction_sees_the_tool_call_and_its_result(api, admin, mock_api_url):
    """El pedido de la extracción trae las líneas de las herramientas ejecutadas, con el resultado guardado."""
    script = Script(("", [("consultar_turnos", {"sucursal": "centro", "fecha": "2026-11-05"})]),
                    ("Tengo libre a las 10.", [("end_call", {"motivo": "terminada"})]),
                    ("{}", []))
    engine, cid = setup(api, admin, mock_api_url, script)
    state, _ = await engine.process_turn(cid, "¿Turnos?", on_message=lambda t: None)
    await engine.wait_extraction(cid)
    state = engine.store.get(cid)
    [tool] = state.messages[-1].tools
    assert state.messages[-1].end_call == "terminada"
    extraction = [r for r in script.requests if "response_format" in r][0]
    prompt = extraction["messages"][1]["content"]
    assert f"herramienta consultar_turnos({tool['arguments']}) → {tool['result']}" in prompt
    assert 'herramienta end_call({"motivo": "terminada"})' in prompt


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_the_next_turn_sees_the_tool_call_and_its_result(api, admin, mock_api_url, make_llm):
    """El turno 2 manda la llamada del turno 1 con su id y el resultado que trajo: el modelo no repite la consulta
    ni inventa el dato."""
    llm = make_llm([("", [TURNOS]), ("A las 10, 11:30 y 16.", []), ("De nada.", [])])
    engine, cid = setup(api, admin, mock_api_url, None, llm=llm)
    state, _ = await engine.process_turn(cid, "¿Tienen turno el 6?", on_message=lambda t: None)
    [tool] = state.messages[-1].tools
    assert tool["name"] == "consultar_turnos" and "09:00" in tool["result"]
    await engine.process_turn(cid, "gracias", on_message=lambda t: None)
    calls, results = exchange(requests_of(llm)[-1])
    assert (tool["id"], "consultar_turnos") in calls and tool["result"] in results


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_the_history_is_the_same_in_every_turn(api, admin, mock_api_url, make_llm):
    """Una vez guardado, el historial no cambia: cada pedido empieza con los mensajes del anterior (prefix cache de
    vLLM)."""
    llm = make_llm([("", [TURNOS]), ("A las 10.", []), ("De nada.", []), ("Chau.", [])])
    engine, cid = setup(api, admin, mock_api_url, None, llm=llm)
    for message in ("turnos", "gracias", "chau"):
        await engine.process_turn(cid, message, on_message=lambda t: None)
    second, third = requests_of(llm)[2], requests_of(llm)[3]
    # El pedido del turno 2 ya trae la herramienta del turno 1: lo que se compara no es una lista vacia.
    assert len(second) >= 6 and "consultar_turnos" in json.dumps(second, default=str)
    assert second == third[:len(second)]




# ---------- Herramienta pedida que el turno no tiene: nunca un bucle sin tope ----------

def llm_requests(llm) -> int:
    if hasattr(llm.client, "messages"):
        return len(llm.client.messages.calls)
    return len(llm.client.chat.completions.requests)


HOTEL = ("consultar_hotel", {"ciudad": "Corrientes"})


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_without_customer_tools_an_unavailable_tool_ends_the_turn(api, admin, mock_api_url, make_llm):
    """Agente sin herramientas (tools=None en el turno) y el modelo pide una: no se ejecuta ni se vuelve a preguntar;
    el turno sigue con lo que dijo el modelo, y la traza lo anota."""
    llm = make_llm([("Ya me fijo.", [HOTEL])] * 5)
    engine, cid = setup(api, admin, mock_api_url, None, tools=(), llm=llm)
    said = []
    state, turn = await engine.process_turn(cid, "¿Hay hotel en Corrientes?", on_message=said.append)
    assert llm_requests(llm) == 1
    assert turn.assistant_message == "Ya me fijo." and turn.status == "active" and not turn.tools
    control = [t for t in state.messages[-1].llm if t["kind"] == "control"]
    assert control and control[0]["input"] == "consultar_hotel" and "no disponible" in control[0]["output"]


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_without_customer_tools_and_without_text_says_the_limit_message(api, admin, mock_api_url, make_llm):
    """Si el modelo solo pidio la herramienta, el turno no queda mudo: limit_message."""
    llm = make_llm([("", [HOTEL])] * 5)
    engine, cid = setup(api, admin, mock_api_url, None, tools=(), llm=llm,
                        tool_settings={"max_calls_per_turn": 2, "limit_message": "No pude con eso."})
    said = []
    _, turn = await engine.process_turn(cid, "¿Hay hotel?", on_message=said.append)
    assert llm_requests(llm) == 1
    assert said == ["No pude con eso."] and turn.assistant_message == "No pude con eso."


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_without_customer_tools_end_call_still_applies(api, admin, mock_api_url, make_llm):
    llm = make_llm([("Chau.", [HOTEL, ("end_call", {"motivo": "terminada"})])])
    engine, cid = setup(api, admin, mock_api_url, None, tools=(), llm=llm)
    _, turn = await engine.process_turn(cid, "chau", on_message=lambda t: None)
    assert turn.status == "completed" and turn.assistant_message == "Chau."


@pytest.mark.parametrize("make_llm", [openai_llm, anthropic_llm], ids=["openai", "anthropic"])
async def test_unknown_tool_name_gets_an_error_and_counts_as_a_round(api, admin, mock_api_url, make_llm):
    """Con herramientas en el turno, un nombre que no es de ellas vuelve al modelo como error y cuenta contra
    max_calls_per_turn: el turno termina en el tope aunque el modelo insista."""
    llm = make_llm([("", [HOTEL])] * 5)
    engine, cid = setup(api, admin, mock_api_url, None, llm=llm,
                        tool_settings={"max_calls_per_turn": 2, "limit_message": "No pude con eso."})
    said = []
    state, turn = await engine.process_turn(cid, "¿Hay hotel?", on_message=said.append)
    assert llm_requests(llm) == 3
    assert said[-1] == "No pude con eso." and turn.assistant_message == "No pude con eso."
    _, results = exchange(requests_of(llm)[1])
    assert json.loads(results[-1]) == {"ok": False, "error": "No existe la herramienta consultar_hotel"}
    assert mock_api.RECEIVED == []
    control = [t for t in state.messages[-1].llm if t["kind"] == "control"]
    assert [t["input"] for t in control] == ["consultar_hotel", "consultar_hotel", "consultar_hotel"]
    assert "no disponible" in control[0]["output"] and "2 vueltas" in control[-1]["output"]


# ---------- base de conocimiento (search_knowledge) ----------

def knowledge_client(api, admin, *, slug="acme", entries=True):
    """Un cliente con plan que incluye la base y, salvo `entries=False`, una base `precios` con una entrada."""
    c = make_client(admin, slug, max_knowledge_entries=10)
    if entries:
        with api.sessions() as s:
            base = KnowledgeBase(client_id=c["id"], slug="precios", name="Precios",
                                 description="Precios y horarios")
            s.add(base)
            s.flush()
            s.add(KnowledgeEntry(base_id=base.id, client_id=c["id"], title="Menu ejecutivo",
                                 content="El menu ejecutivo sale 18000 pesos por persona.", source="manual"))
            s.commit()
    return c


def make_knowledge_engine(api, admin, script, *, definition_extra=None, slug="acme", entries=True):
    c = knowledge_client(api, admin, slug=slug, entries=entries)
    definition = {**reference_data("demo_booking"), "knowledge": {"bases": ["precios"]}}
    if definition_extra:
        definition = {**definition, **definition_extra}
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Conocimiento", "slug": "k",
                                             "definition": definition}).json()
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(agent["id"], c["id"])
    return c, engine, state.conversation_id


async def test_search_knowledge_runs_and_is_recorded(api, admin):
    """El modelo busca, la segunda vuelta trae el resultado, Message.tools lo guarda y la traza lo muestra."""
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "menu"})]),
                    ("El menu ejecutivo sale 18000 pesos por persona.", []))
    _, engine, cid = make_knowledge_engine(api, admin, script)
    said = []
    state, turn = await engine.process_turn(cid, "¿Cuánto sale el menú?", on_message=said.append)
    assert "".join(said) == "Dejame fijarme.El menu ejecutivo sale 18000 pesos por persona."
    # La herramienta va con las de plataforma (origen plataforma), en el mismo pedido.
    assert [t["function"]["name"] for t in script.requests[0]["tools"]] == ["end_call", "search_knowledge"]
    # La segunda vuelta trae el resultado.
    payload = json.loads(script.requests[1]["messages"][-1]["content"])
    assert payload["results"][0]["content"] == "El menu ejecutivo sale 18000 pesos por persona."
    assert payload["results"][0]["base"] == "precios"
    # Message.tools guarda la llamada y su resultado.
    [tool] = state.messages[-1].tools
    assert tool["name"] == "search_knowledge" and "18000 pesos" in tool["result"]
    # La traza: una entrada `kind: herramienta` con type knowledge, sin tool_runs.
    trace = [t for t in state.messages[-1].llm if t["kind"] == "herramienta"]
    assert trace[0]["tool"]["slug"] == "search_knowledge" and trace[0]["tool"]["type"] == "knowledge"
    assert trace[0]["tool"]["ok"] is True and "lexical_only" not in trace[0]["tool"]
    assert "results" in trace[0]["tool"]
    with api.sessions() as s:
        from app.models import ToolRun
        assert s.query(ToolRun).count() == 0


async def test_search_knowledge_next_turn_repeats_the_history(api, admin):
    """El turno siguiente ve la llamada y su resultado (prefix cache): no vuelve a consultar."""
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "menu"})]),
                    ("El menu ejecutivo sale 18000 pesos por persona.", []),
                    ("¿Algo más?", []))
    _, engine, cid = make_knowledge_engine(api, admin, script)
    state, _ = await engine.process_turn(cid, "¿Cuánto sale el menú?", on_message=lambda t: None)
    [tool] = state.messages[-1].tools
    await engine.process_turn(cid, "¿Y hay postre?", on_message=lambda t: None)
    calls, results = exchange(script.requests[-1]["messages"])
    assert (tool["id"], "search_knowledge") in calls and tool["result"] in results


async def test_without_bases_the_agent_offers_exactly_today(api, admin):
    """Sin knowledge en la definicion: las herramientas de plataforma de siempre, sin search_knowledge."""
    c = make_client(admin, max_tools=None)
    definition = reference_data("demo_booking")
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "K", "slug": "k",
                                             "definition": definition}).json()
    script = Script(("Hola.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(agent["id"], c["id"])
    await engine.process_turn(state.conversation_id, "hola", on_message=lambda t: None)
    assert [t["function"]["name"] for t in script.requests[0]["tools"]] == ["end_call"]


def test_agent_bases_resolves_by_client_id(api, admin):
    """Las bases del agente se resuelven por (client_id, slug): la de otro cliente no entra aunque exista."""
    from app.services import knowledge as knowledge_service
    c = knowledge_client(api, admin, slug="acme")       # acme tiene `precios`
    other = make_client(admin, "otro", max_knowledge_entries=10)
    with api.sessions() as s:
        s.add(KnowledgeBase(client_id=other["id"], slug="sucursales", name="Sucursales", description="Otra"))
        s.commit()
    with api.sessions() as s:
        assert knowledge_service.agent_bases(s, c["id"], ["precios", "sucursales"]) == [
            {"slug": "precios", "name": "Precios", "description": "Precios y horarios"}]
        # Un slug que no existe para el cliente queda fuera: un agente sin bases no ofrece search_knowledge.
        assert knowledge_service.agent_bases(s, other["id"], ["precios"]) == []


def test_knowledge_validation_plan_and_bases(api, admin):
    """Plan 0 o base que no existe: 422 con el error por ruta; conflicto de slug con la de plataforma."""
    free = make_client(admin, "free")        # max_knowledge_entries default 0
    definition = {**reference_data("demo_booking"), "knowledge": {"bases": ["precios"]}}
    r = admin.post(f"{V1}/agents", json={"client_id": free["id"], "name": "K", "slug": "k",
                                         "definition": definition})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "knowledge.bases.0"
    # Base que no existe.
    c = make_client(admin, "con_plan", max_knowledge_entries=10)
    r = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "K", "slug": "k",
                                         "definition": definition})
    assert r.status_code == 422 and r.json()["errors"][0]["path"] == "knowledge.bases.0"
    assert "precios" in r.json()["errors"][0]["message"]


async def test_search_knowledge_with_anthropic(api, admin):
    """El cliente nativo de Anthropic ofrece search_knowledge y vuelve el resultado en la segunda vuelta."""
    llm = anthropic_llm([("Dejame fijarme.", [("search_knowledge", {"query": "menu"})]),
                         ("El menu sale 18000 pesos.", [])])
    c = knowledge_client(api, admin)
    definition = {**reference_data("demo_booking"), "knowledge": {"bases": ["precios"]}}
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "K", "slug": "k",
                                             "definition": definition}).json()
    engine = ConversationEngine(llm, ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(agent["id"], c["id"])
    await engine.process_turn(state.conversation_id, "¿Cuánto sale el menú?", on_message=lambda t: None)
    assert "search_knowledge" in [t["name"] for t in llm.client.messages.calls[0]["tools"]]
    calls, results = exchange(requests_of(llm)[-1])
    assert ("toolu_0", "search_knowledge") in calls
    assert any("18000" in r for r in results)


async def test_search_knowledge_only_searches_the_agents_bases(api, admin, monkeypatch):
    """Solo busca en las bases del agente: `interno` (del cliente, de ningun agente) nunca aparece; con una
    base que no es del agente devuelve el error fijo sin buscar."""
    from app.llm.platform_tools import KNOWLEDGE_BASE_UNKNOWN, knowledge_error
    from app.services import knowledge as knowledge_service
    c = knowledge_client(api, admin, slug="acme")
    with api.sessions() as s:
        interno = KnowledgeBase(client_id=c["id"], slug="interno", name="Interno", description="Uso interno")
        s.add(interno)
        s.flush()
        s.add(KnowledgeEntry(base_id=interno.id, client_id=c["id"], title="Codigo interno",
                             content="El codigo interno es zeta.", source="manual"))
        s.commit()
    definition = {**reference_data("demo_booking"), "knowledge": {"bases": ["precios"]}}
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "K", "slug": "k",
                                             "definition": definition}).json()
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "zeta"})]), ("No tengo.", []),
                    ("Dejame fijarme.", [("search_knowledge", {"query": "zeta", "base": "interno"})]),
                    ("No tengo.", []),
                    ("Dejame fijarme.", [("search_knowledge", {"query": "zeta", "base": "inventada"})]),
                    ("No tengo.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(agent["id"], c["id"])
    calls = []
    real_search = knowledge_service.search

    async def spy(*args, **kwargs):
        calls.append(kwargs.get("bases"))
        return await real_search(*args, **kwargs)

    monkeypatch.setattr(knowledge_service, "search", spy)
    # Sin `base`: busca solo en `precios` (no hay resultados de `zeta`, que vive en `interno`).
    await engine.process_turn(state.conversation_id, "zeta", on_message=lambda t: None)
    assert json.loads(script.requests[1]["messages"][-1]["content"]) == {"results": []}
    assert calls == [["precios"]]
    # Con `base="interno"` (de otro agente o del cliente sin asignar): error fijo, sin buscar.
    await engine.process_turn(state.conversation_id, "zeta", on_message=lambda t: None)
    assert json.loads(script.requests[3]["messages"][-1]["content"]) == {
        "results": [], "error": KNOWLEDGE_BASE_UNKNOWN}
    # Con una base inventada: igual.
    await engine.process_turn(state.conversation_id, "zeta", on_message=lambda t: None)
    assert json.loads(script.requests[5]["messages"][-1]["content"]) == json.loads(
        knowledge_error(KNOWLEDGE_BASE_UNKNOWN))
    assert calls == [["precios"]]       # las dos con base invalida no buscaron
    trace = [t for t in engine.store.get(state.conversation_id).messages[-1].llm if t["kind"] == "herramienta"]
    assert trace[0]["tool"]["ok"] is False and trace[0]["tool"]["error"] == KNOWLEDGE_BASE_UNKNOWN
    # El contenido de `interno` nunca aparecio en ningun pedido al modelo.
    assert "El codigo interno es zeta." not in json.dumps(script.requests)


async def test_search_knowledge_without_knowledge_does_not_search(api, admin, monkeypatch):
    """Un agente sin `knowledge`: el nombre se trata como herramienta desconocida y no se llama a la búsqueda."""
    from app.services import knowledge as knowledge_service
    called = []

    async def fail(*args, **kwargs):
        called.append(1)
        raise AssertionError("no tenia que buscar")

    monkeypatch.setattr(knowledge_service, "search", fail)
    c = make_client(admin, max_tools=None)
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json={
        "slug": "consultar_turnos", "type": "http",
        "definition": {"description": "Turnos.", "http": {"method": "GET",
                                                          "url": "https://api.acme.com/turnos"}}}).status_code == 201
    definition = {**reference_data("demo_booking"), "tools": [{"tool": "consultar_turnos"}]}
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "K", "slug": "k",
                                             "definition": definition}).json()
    script = Script(("", [("search_knowledge", {"query": "menu"})]), ("No tengo ese dato.", []))
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(agent["id"], c["id"])
    state, turn = await engine.process_turn(state.conversation_id, "menu", on_message=lambda t: None)
    assert called == []
    assert turn.assistant_message == "No tengo ese dato."
    result = json.loads(script.requests[1]["messages"][-1]["content"])
    assert result == {"ok": False, "error": "No existe la herramienta search_knowledge"}
    control = [t for t in state.messages[-1].llm if t["kind"] == "control"]
    assert control and control[0]["input"] == "search_knowledge"


async def test_search_knowledge_bad_arguments_end_the_turn(api, admin):
    """Argumentos que no son un objeto, o con tipos raros: el turno termina y el modelo recibe un resultado."""
    # El falso del LLM hace json.dumps de cada argumento: un str o una lista llegan como JSON no-objeto.
    for i, args in enumerate(('"precios"', [], {"base": ["x"]}, {"query": 3})):
        script = Script(("Dejame fijarme.", [("search_knowledge", args)]), ("Listo.", []))
        _, engine, cid = make_knowledge_engine(api, admin, script, slug=f"acme{i}")
        state, turn = await engine.process_turn(cid, "menu", on_message=lambda t: None)
        assert turn.assistant_message.endswith("Listo.") and state.status == "active"
        result = json.loads(script.requests[1]["messages"][-1]["content"])
        assert isinstance(result, dict) and result.get("results") == []
    # `base` que no es texto se ignora: busca en las bases del agente con la query.
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "menu", "base": ["x"]})]), ("Listo.", []))
    _, engine, cid = make_knowledge_engine(api, admin, script, slug="acme_base")
    state, turn = await engine.process_turn(cid, "menu", on_message=lambda t: None)
    assert turn.assistant_message.endswith("Listo.") and state.status == "active"
    assert json.loads(script.requests[1]["messages"][-1]["content"])["results"][0]["base"] == "precios"


async def test_search_knowledge_failure_does_not_break_the_turn(api, admin, monkeypatch, caplog):
    """Si la búsqueda lanza, el modelo recibe el error fijo, la traza queda con ok false y se loguea."""
    import logging

    from app.llm.platform_tools import KNOWLEDGE_SEARCH_FAILED, knowledge_error
    from app.services import knowledge as knowledge_service

    async def boom(*args, **kwargs):
        raise RuntimeError("db caida")

    monkeypatch.setattr(knowledge_service, "search", boom)
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "menu"})]), ("No pude.", []))
    _, engine, cid = make_knowledge_engine(api, admin, script)
    with caplog.at_level(logging.ERROR):
        state, turn = await engine.process_turn(cid, "menu", on_message=lambda t: None)
    assert turn.assistant_message.endswith("No pude.") and state.status == "active"
    assert json.loads(script.requests[1]["messages"][-1]["content"]) == json.loads(
        knowledge_error(KNOWLEDGE_SEARCH_FAILED))
    trace = [t for t in state.messages[-1].llm if t["kind"] == "herramienta"]
    assert trace[0]["tool"]["ok"] is False and trace[0]["tool"]["error"] == KNOWLEDGE_SEARCH_FAILED
    assert cid in caplog.text


async def test_search_knowledge_without_embedding_returns_error_and_traces_reason(api, admin, monkeypatch):
    """Sin embedding de la consulta, la búsqueda no devuelve resultados: el modelo recibe el error fijo y la
    traza lleva `ok: false`, el motivo concreto y ya no `lexical_only`."""
    from app.llm.platform_tools import KNOWLEDGE_SEARCH_FAILED, knowledge_error

    async def lenta(emb, batch, timeout, client):
        raise TimeoutError

    from app.services import knowledge as knowledge_service
    monkeypatch.setattr(knowledge_service.embeddings, "_post", lenta)
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "menu"})]), ("No pude.", []))
    _, engine, cid = make_knowledge_engine(api, admin, script)
    state, turn = await engine.process_turn(cid, "menu", on_message=lambda t: None)
    assert turn.assistant_message.endswith("No pude.") and state.status == "active"
    assert json.loads(script.requests[1]["messages"][-1]["content"]) == json.loads(
        knowledge_error(KNOWLEDGE_SEARCH_FAILED))
    trace = [t for t in state.messages[-1].llm if t["kind"] == "herramienta"]
    tool = trace[0]["tool"]
    assert tool["ok"] is False and tool["error"] == KNOWLEDGE_SEARCH_FAILED
    assert tool["reason"] == "embedding: timeout" and "lexical_only" not in tool and tool["results"] == []


async def test_plan_0_hides_search_knowledge_and_send_media(api, admin):
    """El plan se mira en la conversación: con `max_knowledge_entries = 0` (ajuste) no se ofrecen las dos."""
    setup = media_knowledge_setup(api, admin, slug="sinplan")
    # El ajuste deja el plan en 0 después de guardado el agente.
    r = admin.post(f"{V1}/clients/{setup.client['id']}/limit-adjustments",
                   json={"field": "max_knowledge_entries", "mode": "set", "value": 0, "note": "prueba"})
    assert r.status_code == 201, r.text
    script = Script(("Hola.", []))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, _ = await engine.process_turn(cid, "foto", on_message=lambda t: None)
    assert [t["function"]["name"] for t in script.requests[0]["tools"]] == ["end_call"]
    assert [t["name"] for t in state.progress.model_tools] == ["end_call"]
    assert state.progress.knowledge_send_media is False


async def test_knowledge_with_external_is_rejected(api, admin):
    """Con tu propio agente no hay base de conocimiento (igual que tools)."""
    c = make_client(admin, max_knowledge_entries=10)
    definition = {**reference_data("demo_booking"), "external": {"connection": "c", "system": "Sos de Acme."},
                  "knowledge": {"bases": ["precios"]}}
    r = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "K", "slug": "k",
                                         "definition": definition})
    assert r.status_code == 422 and "knowledge" in r.text


# ---------- send_media: fotos y videos de la base (T10) ----------

def _jpeg(rgb) -> bytes:
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (16, 16), rgb).save(buf, "JPEG")
    return buf.getvalue()


def add_knowledge_media(api, client_id, entry_id, *, description="La fachada", color=(200, 30, 30),
                        position=0):
    """Crea un medio de la base con su archivo (normalizado con tool_media) y devuelve (id, MediaItem)."""
    from app.models import KnowledgeEntry, KnowledgeMedia
    from app.services import media_store
    from app.tools import media as tool_media
    item = tool_media._normalize(_jpeg(color), None)
    media_store._write_file(media_store.knowledge_root(), client_id, item.sha256, item.ext, item.data)
    with api.sessions() as s:
        row = KnowledgeMedia(client_id=client_id, entry_id=entry_id, sha256=item.sha256, mime=item.mime,
                             bytes=len(item.data), width=item.width, height=item.height,
                             duration_ms=item.duration_ms, description=description, position=position)
        s.add(row)
        entry = s.get(KnowledgeEntry, entry_id)
        entry.media_text = " ".join(t for t in (entry.media_text, description) if t)
        s.commit()
        return row.id, item


def media_knowledge_setup(api, admin, *, slug="acme", media_count=1, description="La fachada",
                          entry_title="Fachada del local", extra_definition=None):
    """Cliente con plan, una base `info`, una entrada y sus medios; el agente la usa en knowledge."""
    c = make_client(admin, slug, max_tools=None, max_knowledge_entries=10)
    with api.sessions() as s:
        base = KnowledgeBase(client_id=c["id"], slug="info", name="Local", description="Fotos del local")
        s.add(base)
        s.flush()
        entry = KnowledgeEntry(base_id=base.id, client_id=c["id"], title=entry_title, content="", source="manual")
        s.add(entry)
        s.commit()
        entry_id = entry.id
    media = []
    for i in range(media_count):
        desc = f"{description} {i + 1}" if media_count > 1 else description
        media.append(add_knowledge_media(
            api, c["id"], entry_id, description=desc,
            color=((37 * i + 20) % 255, (71 * i + 40) % 255, (113 * i + 60) % 255), position=i))
    definition = {**reference_data("demo_booking"), "knowledge": {"bases": ["info"]}, **(extra_definition or {})}
    agent = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Local", "slug": "local",
                                             "definition": definition})
    assert agent.status_code == 201, agent.text
    return SimpleNamespace(client=c, agent_id=agent.json()["id"], entry_id=entry_id,
                           media_ids=[m[0] for m in media], items=[m[1] for m in media])


def media_knowledge_engine(api, setup, script, *, channel="whatsapp"):
    engine = ConversationEngine(llm_with(script), ConversationStore(api.sessions), DbDefinitions(api.sessions))
    state, _ = engine.start_conversation(setup.agent_id, setup.client["id"], channel=channel, opening=False)
    return engine, state.conversation_id


async def test_send_media_in_whatsapp_sends_the_knowledge_photo(api, admin):
    """En WhatsApp: busca, ve `media`, responde texto + send_media y Message.media trae la fila."""
    from app.conversation.suggested import KNOWLEDGE_MEDIA_WHEN
    from app.models import ConversationMedia
    from app.services import media_store
    setup = media_knowledge_setup(api, admin)
    media_id = setup.media_ids[0]
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]),
                    ("Mirá la fachada.", [("send_media", {"ids": [media_id]})]))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, turn = await engine.process_turn(cid, "¿Tenés foto de la fachada?", on_message=lambda t: None)

    assert [t["function"]["name"] for t in script.requests[0]["tools"]] == [
        "end_call", "search_knowledge", "send_media"]
    send = {t["function"]["name"]: t["function"] for t in script.requests[0]["tools"]}["send_media"]
    assert send["description"] == (
        f"{KNOWLEDGE_MEDIA_WHEN}, mandá con tu respuesta las imágenes o videos de la búsqueda (ids de media).")
    results = json.loads(script.requests[1]["messages"][-1]["content"])["results"]
    assert results[0]["media"] == [{"id": media_id, "tipo": "imagen", "descripcion": "La fachada"}]

    msg = state.messages[-1]
    assert msg.text == "Dejame fijarme. Mirá la fachada." and turn.assistant_message == msg.text
    assert msg.knowledge_media == [{"id": media_id, "estado": "enviado"}]
    assert len(msg.media) == 1 and turn.media == msg.media
    with api.sessions() as s:
        row = s.get(ConversationMedia, msg.media[0])
        assert (row.client_id, row.conversation_id, row.turn) == (setup.client["id"], cid, 1)
        assert (row.tool_slug, row.tool_revision, row.status, row.reason) == ("knowledge:info", 1, "ok", None)
        assert (row.caption, row.sha256, row.bytes) == (
            "La fachada", setup.items[0].sha256, len(setup.items[0].data))
        assert media_store.path_of(row).read_bytes() == setup.items[0].data
    control = [t for t in msg.llm if t["kind"] == "control"]
    assert len(control) == 1
    assert {k: control[0][k] for k in ("kind", "input", "output", "origen", "entrada", "base")} == {
        "kind": "control", "input": f"send_media {media_id}", "output": "enviado",
        "origen": "knowledge", "entrada": setup.entry_id, "base": "info"}
    assert state.progress.knowledge_send_media is True
    assert state.progress.knowledge_media_offered == [media_id]


async def test_voice_never_sees_knowledge_media_nor_send_media(api, admin):
    setup = media_knowledge_setup(api, admin)
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]), ("Sí, hay.", []))
    engine, cid = media_knowledge_engine(api, setup, script, channel="voice")
    state, _ = await engine.process_turn(cid, "¿Tenés foto?", on_message=lambda t: None)
    assert [t["function"]["name"] for t in script.requests[0]["tools"]] == ["end_call", "search_knowledge"]
    result = json.loads(script.requests[1]["messages"][-1]["content"])["results"][0]
    assert "media" not in result
    assert state.progress.knowledge_send_media is False
    assert state.progress.knowledge_media_offered == []
    assert state.messages[-1].media is None and state.messages[-1].knowledge_media is None


async def test_send_media_rejects_invented_and_other_client_ids(api, admin):
    from app.conversation.models import KNOWLEDGE_MEDIA_NOT_OFFERED
    from app.models import ConversationMedia
    setup = media_knowledge_setup(api, admin, slug="acme")
    other = media_knowledge_setup(api, admin, slug="otro")
    own_id, other_id = setup.media_ids[0], other.media_ids[0]
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]),
                    ("Mirá.", [("send_media", {"ids": [own_id, "inventado", other_id]})]))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, _ = await engine.process_turn(cid, "foto", on_message=lambda t: None)
    msg = state.messages[-1]
    assert len(msg.media) == 1
    assert msg.knowledge_media == [
        {"id": own_id, "estado": "enviado"},
        {"id": "inventado", "estado": KNOWLEDGE_MEDIA_NOT_OFFERED},
        {"id": other_id, "estado": KNOWLEDGE_MEDIA_NOT_OFFERED},
    ]
    control = {t["input"].removeprefix("send_media "): t for t in msg.llm if t["kind"] == "control"}
    for rejected in ("inventado", other_id):
        assert control[rejected]["output"] == KNOWLEDGE_MEDIA_NOT_OFFERED
        assert (control[rejected]["origen"], control[rejected]["entrada"], control[rejected]["base"]) == (
            "knowledge", None, None)
    with api.sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
        assert len(rows) == 1 and rows[0].client_id == setup.client["id"]


async def test_send_media_with_non_text_ids_rejects_them_with_the_fixed_reason(api, admin):
    """`ids` con valores que no son texto: el turno termina, el valido sale y los otros se rechazan."""
    from app.conversation.models import KNOWLEDGE_MEDIA_NOT_OFFERED
    setup = media_knowledge_setup(api, admin, slug="idsraros")
    media_id = setup.media_ids[0]
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]),
                    ("Mirá.", [("send_media", {"ids": [media_id, 7, ["x"]]})]))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, turn = await engine.process_turn(cid, "foto", on_message=lambda t: None)
    msg = state.messages[-1]
    assert len(msg.media) == 1 and turn.assistant_message.endswith("Mirá.")
    assert msg.knowledge_media == [
        {"id": media_id, "estado": "enviado"},
        {"id": "7", "estado": KNOWLEDGE_MEDIA_NOT_OFFERED},
        {"id": "['x']", "estado": KNOWLEDGE_MEDIA_NOT_OFFERED},
    ]


async def test_send_media_rejects_deleted_disabled_or_missing_file(api, admin):
    from app.conversation.models import KNOWLEDGE_MEDIA_NOT_AVAILABLE
    from app.models import KnowledgeEntry, KnowledgeMedia
    from app.services import knowledge_media as km_service
    for case, slug in (("borrado", "borrado"), ("deshabilitado", "deshab"), ("sin archivo", "sinfile")):
        setup = media_knowledge_setup(api, admin, slug=slug)
        media_id = setup.media_ids[0]
        script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]), ("No.", []),
                        ("Mirá.", [("send_media", {"ids": [media_id]})]))
        engine, cid = media_knowledge_engine(api, setup, script)
        state, _ = await engine.process_turn(cid, "foto", on_message=lambda t: None)
        assert state.progress.knowledge_media_offered == [media_id]
        with api.sessions() as s:
            if case == "borrado":
                s.delete(s.get(KnowledgeMedia, media_id))
            elif case == "deshabilitado":
                s.get(KnowledgeEntry, setup.entry_id).enabled = False
            else:
                km_service.path_of(s.get(KnowledgeMedia, media_id)).unlink()
            s.commit()
        state, turn = await engine.process_turn(cid, "mandala", on_message=lambda t: None)
        msg = state.messages[-1]
        assert msg.media is None and turn.media is None
        assert msg.knowledge_media == [{"id": media_id, "estado": KNOWLEDGE_MEDIA_NOT_AVAILABLE}]
        control = [t for t in msg.llm if t["kind"] == "control"]
        assert len(control) == 1 and control[0]["output"] == KNOWLEDGE_MEDIA_NOT_AVAILABLE
        assert control[0]["origen"] == "knowledge"
        if case == "sin archivo":
            assert (control[0]["entrada"], control[0]["base"]) == (setup.entry_id, "info")


async def test_send_media_shares_the_five_media_turn_cap_with_tools(api, admin, mock_api_url):
    from app.models import ConversationMedia
    setup = media_knowledge_setup(api, admin, media_count=3, slug="cap")
    c = setup.client
    tool = {"slug": "fotos", "type": "http", "definition": {
        "description": "Trae fotos.", "http": {"method": "GET", "url": mock_api_url + "/media/items?nombres=foto,alfa,foto"},
        "media": {"items": "fotos", "url": "archivo.url", "caption": "descripcion"}}}
    assert admin.post(f"{V1}/clients/{c['id']}/tools", json=tool).status_code == 201
    r = admin.put(f"{V1}/agents/{setup.agent_id}/definition",
                  json={"definition": {**reference_data("demo_booking"), "knowledge": {"bases": ["info"]},
                                       "tools": [{"tool": "fotos"}]}})
    assert r.status_code == 200, r.text
    script = Script(("", [("search_knowledge", {"query": "fachada"})]),
                    ("", [("fotos", {}), ("send_media", {"ids": setup.media_ids})]),
                    ("Listo.", []))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, _ = await engine.process_turn(cid, "fotos", on_message=lambda t: None)
    msg = state.messages[-1]
    assert len(msg.media) == 5
    assert msg.knowledge_media == [
        {"id": setup.media_ids[0], "estado": "enviado"},
        {"id": setup.media_ids[1], "estado": "enviado"},
        {"id": setup.media_ids[2], "estado": "tope de 5 por respuesta"},
    ]
    with api.sessions() as s:
        rows = list(s.scalars(select(ConversationMedia)).all())
    assert len([x for x in rows if x.status == "ok"]) == 5
    rejected = [x for x in rows if x.status == "rechazado"]
    assert len(rejected) == 1 and rejected[0].reason == "tope de 5 por respuesta"
    assert rejected[0].tool_slug == "knowledge:info"


async def test_send_media_history_and_tool_list_are_stable_across_turns(api, admin):
    from app.models import KnowledgeMedia
    setup = media_knowledge_setup(api, admin)
    media_id = setup.media_ids[0]
    script = Script(("Dejame fijarme.", [("search_knowledge", {"query": "fachada"})]),
                    ("Mirá.", [("send_media", {"ids": [media_id]})]),
                    ("¿Algo más?", []), ("Chau.", []))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, _ = await engine.process_turn(cid, "foto", on_message=lambda t: None)
    first_tools = [t["function"]["name"] for t in script.requests[0]["tools"]]
    assert first_tools == ["end_call", "search_knowledge", "send_media"]
    # Se borra el medio: la decision del primer turno queda fija, la lista es igual en el turno 2.
    with api.sessions() as s:
        s.delete(s.get(KnowledgeMedia, media_id))
        s.commit()
    state, _ = await engine.process_turn(cid, "nada", on_message=lambda t: None)
    assert [t["function"]["name"] for t in script.requests[2]["tools"]] == first_tools
    calls, results = exchange(script.requests[2]["messages"])
    assert ("call_send_media_1", "send_media") in calls
    assert any(r == '{"enviados": ["%s"], "no_enviados": []}' % media_id for r in results)
    await engine.process_turn(cid, "gracias", on_message=lambda t: None)
    second, third = script.requests[2]["messages"], script.requests[3]["messages"]
    assert second == third[:len(second)]


async def test_send_media_reply_without_text_still_sends_media(api, admin):
    setup = media_knowledge_setup(api, admin)
    media_id = setup.media_ids[0]
    script = Script(("", [("search_knowledge", {"query": "fachada"})]),
                    ("", [("send_media", {"ids": [media_id]})]))
    engine, cid = media_knowledge_engine(api, setup, script)
    state, turn = await engine.process_turn(cid, "foto", on_message=lambda t: None)
    msg = state.messages[-1]
    assert msg.text == "" and turn.assistant_message == ""
    assert len(msg.media) == 1 and msg.knowledge_media == [{"id": media_id, "estado": "enviado"}]
