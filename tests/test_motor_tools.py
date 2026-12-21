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
from app.tools import schema as S
from scripts.tools import mock_api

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
