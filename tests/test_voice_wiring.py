"""Workflows en el worker de voz: el `entrypoint` real con el arnes (tests/voice_harness.py), en cada modo. Cuando
corre el pre-call, que se dice despues, el corte durante la espera, el arme del post-call y `finalize`."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from livekit.api import SipCallError
from sqlalchemy import select

from app.config import settings
from app.conversation import analysis
from app.models import CallMode, CallRow, CallStatus, ConversationRow, Event, HandoffLeg, ToolRun, WaAccount
from app.services import calls as call_service
from app.voice import worker
from app.whatsapp import team_notify
from scripts.tools import mock_api

from .test_api import V1, admin  # noqa: F401  (admin: fixture)
from .tools_mock import mock_api_url, mock_server  # noqa: F401  (fixtures)
from .voice_harness import FakeCtx as FakeCtxClass
from .voice_harness import (
    CALLER,
    CUSTOMER,
    OPERATORS,
    FakeSession,
    Harness,
    StepSleep,
    add_agent,
    add_area,
    add_tool,
    charge_tool,
    http_tool,
    identify_tool,
    inbound_attributes,
    new_client,
    seed_call,
    team_to_agent,
)

PRE_CALL = {"pre_call": {"tool": "buscar_ficha", "timeout_ms": 1500}}
PHONE = "+5493514440000"


def identify_requests() -> list[dict]:
    return [r for r in mock_api.RECEIVED if r["path"] == "/identificar"]


def charge_requests() -> list[dict]:
    return [r for r in mock_api.RECEIVED if r["path"] == "/cobrar"]


@pytest.fixture
def client(admin):  # noqa: F811
    return new_client(admin)


@pytest.fixture
def agent(admin, client, mock_api_url):  # noqa: F811
    """Con pre-call, y con post-call handoff_accepted."""
    add_tool(admin, client, identify_tool(mock_api_url))
    add_tool(admin, client, charge_tool(mock_api_url))
    area = add_area(admin, client)
    return add_agent(admin, client, area=area, workflows={
        **PRE_CALL, "post_call": {"tool": "registrar_cobro", "when": "handoff_accepted"}})


def always_agent(admin, client, base):  # noqa: F811
    add_tool(admin, client, charge_tool(base))
    return add_agent(admin, client, workflows={"post_call": {"tool": "registrar_cobro", "when": "always"}})


def inbound_id(api) -> str:
    with api.sessions() as s:
        return s.scalars(select(CallRow.conversation_id)).one()


def row(api, conversation_id: str) -> ConversationRow:
    with api.sessions() as s:
        return s.get(ConversationRow, conversation_id)


def start_mode(api, agent, client, mode: str, monkeypatch) -> tuple[dict, dict | None, str]:
    """(metadata, atributos de la entrante, telefono que tiene que llegar en {{call.phone}})."""
    if mode == "entrante":
        return {}, inbound_attributes(), CALLER
    if mode == "whatsapp":
        return {}, inbound_attributes(wa_id="5493513962553"), CALLER
    if mode == "equipo":
        team_to_agent(monkeypatch, api)
        return {}, inbound_attributes(), CALLER
    call_mode, extra, phone = {
        "saliente": (CallMode.saliente, {"phone": PHONE}, PHONE),
        "celular": (CallMode.celular, {"phone": PHONE, "trial": True}, PHONE),
        "web": (CallMode.web, {"call_link_id": "link"}, None),
        "prueba": (CallMode.prueba, {}, None),
    }[mode]
    conversation_id = seed_call(api, agent["id"], client["id"], call_mode, phone)
    return {"conversation_id": conversation_id, **extra}, None, phone


# --- Pre-call en cada modo ------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["entrante", "whatsapp", "saliente", "celular", "web", "prueba", "equipo"])
def test_pre_call_runs_once_before_everything(api, agent, client, mode, monkeypatch):
    metadata, attributes, phone = start_mode(api, agent, client, mode, monkeypatch)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch)
    asyncio.run(h.run(metadata, attributes=attributes))

    assert h.order.count("pre_call") == 1
    assert h.order.index("pre_call") < h.order.index("session.start")
    if "create_sip_participant" in h.order:
        assert h.order.index("pre_call") < h.order.index("create_sip_participant")
    assert h.order[-1] == "say:Hola María Gómez, soy Ana."
    got = identify_requests()
    assert len(got) == 1
    assert json.loads(got[0]["body"])["from"] == (phone or "")      # {{call.phone}}: siempre la otra punta
    # Con el corte y el cierre ya registrados: si no, una persona que corta en la espera se pierde.
    assert ("registered", True, True) in h.log


def test_inbound_keeps_the_asterisk_line_for_the_full_recording(api, agent, client, monkeypatch):
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes={**inbound_attributes(), "atentina.line": "1731342342.7"}))
    assert h.call(inbound_id(api)).line_id == "1731342342.7"


@pytest.mark.parametrize("record", [True, False])
def test_outbound_asks_asterisk_for_the_full_recording(api, agent, client, monkeypatch, record):
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.saliente, PHONE)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({"conversation_id": conversation_id, "phone": PHONE, "record_full_call": record}))
    (request,) = h.ctx.sip_requests
    assert dict(request.headers) == ({"X-Atentina-Rec": conversation_id} if record else {})


def test_loadtest_does_not_run_pre_call(api, agent, client, monkeypatch):
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.loadtest)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch)
    asyncio.run(h.run({"conversation_id": conversation_id, "loadtest": True}))
    assert "pre_call" not in h.order and identify_requests() == []
    assert "session.start" in h.order


def test_agent_without_workflows_behaves_as_today(api, admin, client, monkeypatch):
    agent = add_agent(admin, client)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    conversation_id = inbound_id(api)
    # El primer mensaje renderizado (sin valor, {{nombre}} queda vacio), y ninguna marca del post-call.
    assert "pre_call" not in h.order and h.order[-1] == "say:Hola, soy Ana."
    conv = row(api, conversation_id)
    assert (conv.post_call_status, conv.post_call_attempts, conv.post_call_next_at) == (None, 0, None)
    assert conv.agent_id == agent["id"]
    assert h.call(conversation_id).status == CallStatus.finalizada


# --- Apertura -------------------------------------------------------------------------------------

def test_opening_is_rendered_empty_when_the_tool_fails(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    add_tool(admin, client, http_tool("buscar_ficha", mock_api_url + "/falla", method="GET", assign=[
        {"var": "nombre", "path": "name"}], query={"veces": {"type": "string", "value": "99"},
                                                   "clave": {"type": "string", "value": "apertura"}}))
    add_agent(admin, client, workflows=PRE_CALL)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    conversation_id = inbound_id(api)
    assert h.order[-1] == "say:Hola, soy Ana."      # no se lee "{{nombre}}"
    state = api.engine.store.get(conversation_id)
    assert state.messages[0].text == "Hola, soy Ana." and state.progress.variables == {}
    with api.sessions() as s:
        run = s.scalars(select(ToolRun).where(ToolRun.conversation_id == conversation_id)).one()
    assert (run.ok, run.status_code, run.slug) == (False, 503, "buscar_ficha")


def test_slow_pre_call_expires_and_its_late_result_is_ignored(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    add_tool(admin, client, http_tool("buscar_ficha", mock_api_url + "/lento", method="GET", assign=[
        {"var": "nombre", "path": "ok"}], query={"segundos": {"type": "string", "value": "0.6"}}))
    add_agent(admin, client, workflows={"pre_call": {"tool": "buscar_ficha", "timeout_ms": 200}})
    h = Harness(api, monkeypatch)
    state_at_start = {}

    async def during(h):
        state_at_start["say"] = h.order[-1]
        await asyncio.wait(api.engine._late_pre_calls)
        await asyncio.sleep(0)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    conversation_id = inbound_id(api)
    assert state_at_start["say"] == "say:Hola, soy Ana."
    assert api.engine.store.get(conversation_id).progress.variables == {}
    with api.sessions() as s:
        assert s.scalars(select(ToolRun).where(ToolRun.conversation_id == conversation_id)).one().ok is True


def test_team_fallback_rewrites_the_opening_not_what_was_said(api, agent, monkeypatch):
    team_to_agent(monkeypatch, api, spoken="Hola {{nombre}}, esto se dijo en la espera.")
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    messages = api.engine.store.get(inbound_id(api)).messages
    assert [m.text for m in messages] == ["Hola {{nombre}}, esto se dijo en la espera.", "Hola María Gómez, soy Ana."]
    assert h.order[-1] == "say:Hola María Gómez, soy Ana."


def test_campaign_keeps_its_opening_and_data(api, admin, client, agent, monkeypatch):
    with api.sessions() as s:
        state, text = api.engine.new_conversation(agent["id"], client["id"], session=s,
                                                  variables={"contact": {"nombre": "Pedro", "deuda": "100"}},
                                                  call={"phone": PHONE, "to": PHONE, "direction": "outbound",
                                                        "mode": "saliente"})
        api.engine.store.add(s, state)
        s.flush()
        s.add(CallRow(conversation_id=state.conversation_id, client_id=client["id"], mode=CallMode.saliente, phone=PHONE))
        s.commit()
    # Con pre-call, el primer mensaje espera sus datos para renderizarse.
    assert text == "Hola {{nombre}}, soy Ana."
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({"conversation_id": state.conversation_id, "phone": PHONE}))
    # El pre-call pisa al contacto (nombre); lo demas del contacto sigue.
    assert h.order[-1] == "say:Hola María Gómez, soy Ana."
    progress = api.engine.store.get(state.conversation_id).progress
    assert progress.variables["nombre"] == "María Gómez" and progress.variables["deuda"] == "100"
    assert progress.variables["situacion"] == "single" and progress.variable_sources["deuda"] == "contact"


# --- Corte durante el pre-call --------------------------------------------------------------------

def assert_never_started(h: Harness, api, conversation_id: str, reason: str) -> None:
    assert "session.start" not in h.order and "create_sip_participant" not in h.order
    assert not [x for x in h.order if x.startswith("say:")]
    call = h.call(conversation_id)
    assert call.status == CallStatus.finalizada and call.ended_reason == reason     # finalize corrio
    assert call.started_at is None
    assert row(api, conversation_id).post_call_status is None


def always_pre_call_agent(admin, client, base):  # noqa: F811
    add_tool(admin, client, identify_tool(base))
    add_tool(admin, client, charge_tool(base))
    return add_agent(admin, client, workflows={**PRE_CALL, "post_call": {"tool": "registrar_cobro", "when": "always"}})


def test_customer_hangs_up_during_pre_call(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    always_pre_call_agent(admin, client, mock_api_url)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch, lambda ctx: ctx.room.leave(CUSTOMER))
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    assert_never_started(h, api, inbound_id(api), "customer_hangup")


def test_customer_was_already_gone_when_pre_call_ended(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    # Se fue sin que corriera el handler: no hay salida que avisar, y el worker igual lo ve.
    always_pre_call_agent(admin, client, mock_api_url)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch, lambda ctx: ctx.room.remote_participants.clear())
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    assert_never_started(h, api, inbound_id(api), "customer_hangup")


def test_api_hang_up_during_outbound_pre_call_does_not_dial(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    # POST hang_up: pone el motivo y borra la room, sin salida de participante (services/calls.py).
    agent = always_pre_call_agent(admin, client, mock_api_url)
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.saliente, PHONE)

    def hang_up(ctx):
        with api.sessions() as s:
            call_service.update_call(s, conversation_id, ended_reason=call_service.HANGUP_REASON)
        ctx.room.connected = False

    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch, hang_up)
    asyncio.run(h.run({"conversation_id": conversation_id, "phone": PHONE}))
    assert_never_started(h, api, conversation_id, call_service.HANGUP_REASON)


def test_closed_room_during_pre_call_in_any_mode(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    agent = always_pre_call_agent(admin, client, mock_api_url)
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.web)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch, lambda ctx: setattr(ctx.room, "connected", False))
    asyncio.run(h.run({"conversation_id": conversation_id, "call_link_id": "link"}))
    assert "session.start" not in h.order and h.call(conversation_id).status == CallStatus.finalizada


def test_team_fallback_cut_keeps_the_time_of_the_team(api, agent, monkeypatch):
    team_to_agent(monkeypatch, api)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch, lambda ctx: ctx.room.leave(CUSTOMER))
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    assert "session.start" not in h.order
    assert h.call(inbound_id(api)).duration_seconds >= 30      # corren desde que entro al equipo


# --- Arme del post-call ---------------------------------------------------------------------------

def transfer(seen: dict, api, conversation_id=None):
    async def during(h):
        await h.session.agent.on_handoff("Ventas", False)
        seen["status"] = row(api, conversation_id or inbound_id(api)).post_call_status
    return during


def test_connected_operator_arms_handoff_accepted(api, agent, monkeypatch):
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("dtmf", "PERSON", "2")])
    seen: dict = {}
    asyncio.run(h.run({}, attributes=inbound_attributes(), during=transfer(seen, api)))
    assert seen["status"] == "armed"
    conv = row(api, inbound_id(api))
    # finalize deja la extraccion final en la cola: el post-call espera a que termine.
    assert conv.analysis_status == "pending" and conv.post_call_status == "armed"
    asyncio.run(analysis.run_once(api.sessions, api.engine))
    conv = row(api, inbound_id(api))
    assert conv.analysis_status == "done" and conv.post_call_status == "pending"
    assert conv.post_call_next_at is not None


def test_caller_keys_during_the_transfer_only(api, agent, monkeypatch):
    """Las teclas de quien llama quedan en la conversacion mientras hay derivacion, con el tramo si esta conectado;
    la RoomLine sigue registrada despues, sin guardarlas (las del agente son de otra parte)."""
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("dtmf", "PERSON", "2")])
    base = worker.transfer.RoomLine

    class KeyLine(base):
        async def dial(self, identity, phone, ring_seconds):
            self.on_dtmf("1")
            return await super().dial(identity, phone, ring_seconds)

        async def connect(self, identity):
            self.on_dtmf("5")
            await super().connect(identity)

    monkeypatch.setattr(worker.transfer, "RoomLine", KeyLine)
    seen: dict = {}

    async def during(h):
        await h.session.agent.on_handoff("Ventas", False)
        seen["after"] = h.line.on_dtmf

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert seen["after"] is None
    conv = inbound_id(api)
    keys = [m for m in api.engine.store.get(conv).messages if m.dtmf]
    with api.sessions() as s:
        leg = s.scalars(select(HandoffLeg.id).where(HandoffLeg.result == "connected")).one()
        digits = [e.data["digit"] for e in s.scalars(select(Event).where(Event.type == "call.dtmf"))]
    assert [(m.role, m.text, m.handoff_leg) for m in keys] == [("user", "Marcó 1", None), ("user", "Marcó 5", leg)]
    assert digits == ["1", "5"]


def test_operator_not_connected_does_not_arm(api, agent, monkeypatch):
    h = Harness(api, monkeypatch, script={k: "no_answer" for k in OPERATORS})
    seen: dict = {}
    asyncio.run(h.run({}, attributes=inbound_attributes(), during=transfer(seen, api)))
    assert seen["status"] is None and row(api, inbound_id(api)).post_call_status is None


def test_no_transfer_does_not_arm_handoff_accepted(api, agent, monkeypatch):
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    assert row(api, inbound_id(api)).post_call_status is None


def test_always_arms_when_connected(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    always_agent(admin, client, mock_api_url)
    h = Harness(api, monkeypatch)
    seen: dict = {}

    async def during(h):
        seen["status"] = row(api, inbound_id(api)).post_call_status

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert seen["status"] == "armed"
    conv = row(api, inbound_id(api))
    assert conv.analysis_status == "pending" and conv.post_call_status == "armed"
    asyncio.run(analysis.run_once(api.sessions, api.engine))
    conv = row(api, inbound_id(api))
    assert conv.analysis_status == "done" and conv.post_call_status == "pending"


def test_always_does_not_arm_when_the_call_never_connected(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    agent = always_agent(admin, client, mock_api_url)
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.saliente, PHONE)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({"conversation_id": conversation_id, "phone": PHONE}, sip_error=RuntimeError("sin canal")))
    assert h.call(conversation_id).status == CallStatus.fallida
    assert row(api, conversation_id).post_call_status is None


@pytest.mark.parametrize("error,reason,text", [
    (SipCallError("canceled", "twirp error unknown: sip request timed out", status=408), "no_answer", "No atendió"),
    (SipCallError("unavailable", "busy", status=503, metadata={"sip_status_code": "486"}), "busy", "Ocupado"),
    (RuntimeError("sin canal"), "sip_call_failed", "sin canal")])
def test_outbound_that_does_not_connect_keeps_a_readable_error(api, agent, client, monkeypatch, error, reason, text):
    # No atendió y ocupado no son fallas: la llamada guarda el resultado legible; el error de LiveKit, solo el log.
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.saliente, PHONE)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({"conversation_id": conversation_id, "phone": PHONE}, sip_error=error))
    call = h.call(conversation_id)
    assert (call.status, call.ended_reason, call.error) == (CallStatus.fallida, reason, text)


@pytest.mark.parametrize("mode,extra", [(CallMode.prueba, {}), (CallMode.loadtest, {"loadtest": True}),
                                        (CallMode.celular, {"phone": PHONE, "trial": True})])
def test_test_modes_do_not_arm(api, admin, client, mock_api_url, monkeypatch, mode, extra):  # noqa: F811
    agent = always_agent(admin, client, mock_api_url)
    conversation_id = seed_call(api, agent["id"], client["id"], mode, extra.get("phone"))
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({"conversation_id": conversation_id, **extra}))
    assert row(api, conversation_id).post_call_status is None


# --- finalize -------------------------------------------------------------------------------------

def test_finalize_leaves_the_analysis_to_the_queue(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    """El worker no extrae ni espera: deja la extraccion final en pending y el post-call armed. La cola de la app
    la corre y, recien ahi, el post-call pasa a pending con los datos."""
    always_agent(admin, client, mock_api_url)
    from app.conversation.models import Message
    api.llm.extractions = [{"contact_name": "Juan"}]

    async def during(h):
        state = api.engine.store.get(inbound_id(api))
        state.messages += [Message(role="user", text="Soy Juan"), Message(role="assistant", text="Hola Juan")]
        api.engine.store.save(state)

    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    conv = row(api, inbound_id(api))
    assert api.llm.extract_calls == []      # el turno completed no extrajo en el proceso de la llamada
    assert conv.analysis_status == "pending" and conv.fields["contact_name"] is None
    assert conv.post_call_status == "armed"
    asyncio.run(analysis.run_once(api.sessions, api.engine))
    conv = row(api, inbound_id(api))
    assert conv.analysis_status == "done" and conv.fields["contact_name"] == "Juan"
    assert conv.post_call_status == "pending"       # el post-call ve lo extraido


def test_finalize_does_not_call_engine_finish(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    """Un LLM lento o caido no alarga el cierre: finalize ya no espera la extraccion."""
    always_agent(admin, client, mock_api_url)

    async def boom(conversation_id, timeout=10):
        raise RuntimeError("extraccion")

    monkeypatch.setattr(api.engine, "finish", boom)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    assert h.call(inbound_id(api)).status == CallStatus.finalizada
    assert row(api, inbound_id(api)).analysis_status == "pending"


@pytest.mark.parametrize("how", ["fallida", "borrada"])
def test_finalize_marks_pending_with_a_failed_or_missing_call(api, admin, client, mock_api_url, monkeypatch, how):  # noqa: F811
    # finalize hace return al ver esto: la marca tiene que ir antes.
    always_agent(admin, client, mock_api_url)

    async def during(h):
        conversation_id = inbound_id(api)
        seen.append(conversation_id)
        with api.sessions() as s:
            call = s.get(CallRow, conversation_id)
            if how == "fallida":
                call.status = CallStatus.fallida
            else:
                s.delete(call)
            s.commit()

    seen: list = []
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert row(api, seen[0]).analysis_status == "pending"
    asyncio.run(analysis.run_once(api.sessions, api.engine))
    assert row(api, seen[0]).post_call_status == "pending"


def test_customer_hangs_up_with_operator_connected_runs_post_call(api, agent, monkeypatch):
    from app.conversation import workflows
    # El operador esta conectado y el cliente corta: se mueve la room y finalize deja pendiente el cobro.
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("left", CUSTOMER)])

    async def during(h):
        await h.session.agent.on_handoff("Ventas", False)
        h.ctx.room.leave(CUSTOMER)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    conversation_id = inbound_id(api)
    assert row(api, conversation_id).post_call_status == "armed"
    asyncio.run(analysis.run_once(api.sessions, api.engine))
    assert row(api, conversation_id).post_call_status == "pending"
    asyncio.run(workflows.run_once(api.sessions, api.engine))
    assert row(api, conversation_id).post_call_status == "done"
    got = charge_requests()
    assert len(got) == 1 and got[0]["headers"]["idempotency-key"] == f"{conversation_id}:post_call"
    assert json.loads(got[0]["body"]) == {"conversation_id": conversation_id, "from": CALLER}


def test_customer_hangs_up_during_a_transfer_deletes_the_room_and_ends(api, agent, monkeypatch):
    """Corta el cliente con la derivacion en curso: se borra la room y el cierre sigue. ctx.delete_room ya devuelve un
    Task (livekit-agents 1.8): envuelto en create_task tiraba TypeError, no corria ctx.shutdown y quedaba en_curso."""
    h = Harness(api, monkeypatch, script=OPERATORS)
    base = worker.transfer.RoomLine

    class HangUpLine(base):
        async def connect(self, identity):
            await super().connect(identity)
            h.ctx.room.leave(CUSTOMER)      # sale de la room con la persona conectada
            self.events.put_nowait(("left", CUSTOMER))

    monkeypatch.setattr(worker.transfer, "RoomLine", HangUpLine)

    async def during(h):
        await h.session.agent.on_handoff("Ventas", False)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.ctx.reason == "customer_hangup" and "delete_room" in h.order
    call = h.call(inbound_id(api))
    assert call.status == CallStatus.finalizada and call.ended_reason == "customer_hangup"


def test_shutdown_process_timeout_covers_the_worst_finalize(api, agent, monkeypatch):
    """El SDK mata el proceso al vencer shutdown_process_timeout: cubre los avisos de WhatsApp y el margen de las
    escrituras. La extraccion final ya no se espera aca (la corre la cola de la app)."""
    assert worker.SHUTDOWN_PROCESS_TIMEOUT == worker.NOTICE_WAIT_SECONDS + worker.SHUTDOWN_MARGIN_SECONDS
    assert worker.worker_options().shutdown_process_timeout == worker.SHUTDOWN_PROCESS_TIMEOUT
    assert worker.SHUTDOWN_PROCESS_TIMEOUT <= 20.0


# --- Avisos por WhatsApp y variables en la llamada -------------------------------------------------

class FakeGraph:
    def __init__(self):
        self.sent: list[tuple] = []

    async def send_template(self, pnid, to, name, language, params=None):
        self.sent.append((to, name, params))
        return {"messages": [{"id": f"wamid.{len(self.sent)}"}]}

    async def aclose(self):
        pass


NOTICE = {"name": "equipo_consulta", "language": "es_AR", "params": ["nombre", "ficha", "cliente", "resumen"]}


@pytest.fixture
def consultas(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    """Agente con pre-call, un area de llamada (Ventas) y una de aviso (Consultas), y el Graph falso."""
    add_tool(admin, client, identify_tool(mock_api_url))
    add_tool(admin, client, charge_tool(mock_api_url))
    ventas = add_area(admin, client)
    agent = add_agent(admin, client, area=ventas, workflows={
        **PRE_CALL, "post_call": {"tool": "registrar_cobro", "when": "handoff_accepted"}})
    with api.sessions() as s:
        account = WaAccount(client_id=client["id"], agent_id=agent["id"], phone_number_id="111", waba_id="222",
                            display_phone_number="+54 351 000", name="Prueba")
        s.add(account)
        s.commit()
        account_id = account.id
    member = admin.post(f"{V1}/team", params={"client_id": client["id"]},
                        json={"name": "Lía", "phone": "3513333333", "whatsapp_notify": True}).json()["id"]
    area = admin.post(f"{V1}/handoff-areas", params={"client_id": client["id"]}, json={
        "name": "Consultas", "description": "Lo demas", "member_ids": [member], "delivery": "whatsapp",
        "whatsapp": {"account_id": account_id, "template": NOTICE}})
    assert area.status_code == 201, area.text
    definition = dict(agent["definition"])
    definition["handoff"] = {"areas": [{"area_id": ventas, "when": "Precios"},
                                       {"area_id": area.json()["id"], "when": "Lo demas"}],
                             "summary_prompt": SUMMARY_PROMPT}
    r = admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": definition})
    assert r.status_code == 200, r.text
    graph = FakeGraph()
    monkeypatch.setattr(team_notify, "GraphClient", lambda token, version: graph)
    return graph


# El pedido del resumen del agente (handoff.summary_prompt de `consultas`), y los que recibio summarize.
SUMMARY_PROMPT = "Resumí para quien atiende: nombre y motivo."
summary_prompts: list[str] = []


async def stub_summary(llm, conversation, prompt):
    summary_prompts.append(prompt)
    return "Pide un turno"


def notified(api) -> list[Event]:
    with api.sessions() as s:
        return list(s.scalars(select(Event).where(Event.type == "handoff.notified")))


def test_get_vars_and_spawn_notice_reach_the_transfer(api, consultas, admin, client, monkeypatch):
    # El whisper oye lo oculto del pre-call, y el aviso lo lleva.
    monkeypatch.setattr(worker.transfer, "summarize", stub_summary)
    ventas = admin.get(f"{V1}/handoff-areas", params={"client_id": client["id"]}).json()
    ventas = next(a for a in ventas if a["name"] == "Ventas")
    r = admin.patch(f"{V1}/handoff-areas/{ventas['id']}", json={"messages": {"whisper": "{{nota_operador}}. Marcá 1."}})
    assert r.status_code == 200, r.text
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("dtmf", "PERSON", "2")])

    async def during(h):
        await h.session.agent.on_handoff("Ventas", False)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert ("whisper", "María Gómez, al día. Marcá 1.") in h.line.log


def test_notice_with_the_customer_on_the_line(api, consultas, monkeypatch):
    monkeypatch.setattr(worker.transfer, "summarize", stub_summary)
    summary_prompts.clear()
    h = Harness(api, monkeypatch)

    async def during(h):
        await h.session.agent.on_handoff("Consultas", False)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    [(_, name, params)] = consultas.sent
    assert name == "equipo_consulta"
    assert params == ["María Gómez", "Ficha: https://fichas.test/c/1", CALLER, "Pide un turno"]
    assert summary_prompts == [SUMMARY_PROMPT]    # el resumen se pide con el texto del agente
    assert ("say", "Ya le avisé a Consultas. Te van a contactar.") in h.line.log
    assert len(notified(api)) == 1
    # Un aviso no arma el post-call de handoff_accepted.
    assert row(api, inbound_id(api)).post_call_status is None


def test_customer_gone_before_the_notice_still_sends_it(api, consultas, monkeypatch):
    monkeypatch.setattr(worker.transfer, "summarize", stub_summary)
    h = Harness(api, monkeypatch)

    async def during(h):
        h.ctx.room.leave(CUSTOMER)
        await h.session.agent.on_handoff("Consultas", False)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert len(consultas.sent) == 1 and len(notified(api)) == 1
    assert h.line is None    # sin nadie en la linea, no se arma el lado de LiveKit


def test_customer_gone_during_a_slow_summary_finalize_waits_and_sends_once(api, consultas, monkeypatch):
    finished: list = []
    real_end = analysis.end

    async def slow(llm, conversation, prompt):
        await asyncio.sleep(0.2)
        return "Pide un turno"

    def end(sessions, conversation_id):
        finished.append(len(consultas.sent))
        real_end(sessions, conversation_id)

    monkeypatch.setattr(worker.transfer, "summarize", slow)
    monkeypatch.setattr(worker.analysis, "end", end)
    h = Harness(api, monkeypatch)

    async def during(h):
        task = h.session.agent.on_handoff("Consultas", False)
        await asyncio.sleep(0.05)
        assert consultas.sent == []
        h.line.events.put_nowait(("left", CUSTOMER))
        h.ctx.room.leave(CUSTOMER)
        await task

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert finished == [1], "finalize espera el aviso antes de cerrar el analisis"
    assert len(consultas.sent) == 1 and len(notified(api)) == 1
    # Corto: no se le dice que se avisó.
    assert ("say", "Ya le avisé a Consultas. Te van a contactar.") not in h.line.log


def test_finalize_does_not_wait_forever_for_a_notice(api, consultas, monkeypatch):
    async def stuck(llm, conversation, prompt):
        await asyncio.sleep(60)

    monkeypatch.setattr(worker.transfer, "summarize", stuck)
    monkeypatch.setattr(worker.transfer, "SUMMARY_TIMEOUT", 60.0)
    monkeypatch.setattr(worker, "NOTICE_WAIT_SECONDS", 0.05)
    h = Harness(api, monkeypatch)

    async def during(h):
        h.ctx.room.leave(CUSTOMER)
        await h.session.agent.on_handoff("Consultas", False)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).status == CallStatus.finalizada and consultas.sent == []


def test_customer_gone_before_an_emergency_changes_nothing(api, consultas, monkeypatch):
    # Un area de llamada sin nadie en la linea termina como siempre: sin marcar y sin aviso.
    h = Harness(api, monkeypatch, script=OPERATORS)

    async def during(h):
        h.ctx.room.leave(CUSTOMER)
        await h.session.agent.on_handoff("Ventas", False)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert consultas.sent == [] and h.line is None
    with api.sessions() as s:
        assert s.scalars(select(HandoffLeg)).all() == []
        assert not list(s.scalars(select(Event).where(Event.type.like("handoff.%"))))


# --- duracion -------------------------------------------------------------------------------------

def test_slow_finalize_does_not_add_seconds(api, admin, client, monkeypatch):  # noqa: F811
    """Los segundos van hasta que corta el cliente: lo que tarde finalize (90 s simulados) no suma."""
    import datetime

    from app.voice import direct

    from .voice_harness import Clock

    add_agent(admin, client)
    clock = Clock(monkeypatch, worker, direct)
    real_end = analysis.end

    def slow_end(sessions, conversation_id):
        clock.skip(90)
        real_end(sessions, conversation_id)

    monkeypatch.setattr(worker.analysis, "end", slow_end)
    cut = {}

    async def during(h):
        cut["at"] = direct.utcnow()
        h.ctx.room.leave(CUSTOMER)

    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    call = h.call(inbound_id(api))
    assert call.status == CallStatus.finalizada and call.duration_seconds <= 1
    assert call.ended_at < cut["at"] + datetime.timedelta(seconds=30)


# --- Progreso de la derivacion en pantalla (tema handoff_status) ----------------------------------

class FakeData:
    """direct.DataSender sin LiveKit: guarda (tema, datos, destinatarios)."""
    sent: list = []

    def __init__(self, room):
        pass

    def send(self, topic, data, to=None):
        FakeData.sent.append((topic, data, to))


def progress_call(api, agent, client, monkeypatch, metadata: dict, mode: CallMode = CallMode.prueba,
                  attributes=None):
    FakeData.sent = []
    monkeypatch.setattr(worker.direct, "DataSender", FakeData)
    if attributes is None:
        metadata = {"conversation_id": seed_call(api, agent["id"], client["id"], mode), **metadata}
    h = Harness(api, monkeypatch, script={"+5493511111111": "no_answer", "+5493512222222": "confirm"},
                connected=[("dtmf", "PERSON", "2")])

    async def during(h):
        await h.session.agent.on_handoff("Ventas", False)
        await h.session.agent.on_handoff("Ventas", False)

    asyncio.run(h.run(metadata, attributes=attributes, during=during))
    return FakeData.sent


def test_progress_goes_to_the_customer_with_names_in_the_panel_test(api, agent, client, monkeypatch):
    sent = progress_call(api, agent, client, monkeypatch, {"handoff_progress": "names"})
    assert sent and {(topic, tuple(to)) for topic, _, to in sent} == {("handoff_status", (CUSTOMER,))}
    finals = [data for _, data, _ in sent if data["state"] != "running"]
    # Dos derivaciones en la misma llamada: cada una con su id y su final.
    assert [(d["id"], d["state"]) for d in finals] == [(1, "connected"), (2, "connected")]
    assert [leg["person"] for leg in finals[0]["legs"]] == ["Ana", "Juan"]


def test_progress_is_anonymous_in_the_link(api, agent, client, monkeypatch):
    sent = progress_call(api, agent, client, monkeypatch, {"call_link_id": "link", "handoff_progress": "anonymous"},
                         mode=CallMode.web)
    assert sent and all(leg["person"] is None for _, data, _ in sent for leg in data["legs"])


@pytest.mark.parametrize("metadata", [{}, {"from_landing": True}, {"handoff_progress": "otra"}])
def test_no_progress_without_the_flag(api, agent, client, monkeypatch, metadata):
    assert progress_call(api, agent, client, monkeypatch, metadata) == []


def test_no_progress_by_phone(api, agent, client, monkeypatch):
    assert progress_call(api, agent, client, monkeypatch, {}, attributes=inbound_attributes()) == []


# --- Atención del turno (turn_attention; docs/features/ATENCION_TURNO.md) --------------------------

ATTENTION = {"enabled": True, "reminder_after_ms": 7000, "reminder_max": 2,
             "reminder_gap_ms": 8000, "end_after_ms": 30000, "transcription_timeout_ms": 3000}
REMINDER = f"say:{settings.voice_no_response_reminder} Hola, soy Ana."


async def tick(times: int = 4) -> None:
    """Pasos de loop para que el watchdog corra hasta su próxima espera (say del arnes incluido)."""
    for _ in range(times):
        await asyncio.sleep(0)


def attention_agent(admin, client, **extra) -> dict:
    """Agente de DID con el watchdog prendido (sin pre-call: la apertura es "Hola, soy Ana.");
    `turn_attention` en extra pisa campos del bloque."""
    return add_agent(admin, client, turn_attention={**ATTENTION, **extra.pop("turn_attention", {})}, **extra)


def run_attention(api, monkeypatch, during, **extra) -> Harness:
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch, **extra)
    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    return h


def test_mute_call_reminds_and_ends_with_no_response(api, admin, client, monkeypatch):
    """Llamada muda con 7/2/8/30: repite el saludo a los 7, insiste a los 15 y corta a los 30
    con aviso y ended_reason=no_response."""
    attention_agent(admin, client)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        assert h.order[-1] == "say:Hola, soy Ana."      # sonó la apertura
        await tick()
        sleep.expect(7.0)
        await tick()
        assert REMINDER in h.order
        sleep.expect(8.0)
        await tick()
        assert f"say:{settings.voice_no_response_second_no_areas}" in h.order
        sleep.expect(15.0)      # 30 - 15: cierre
        await tick(10)
        assert f"say:{settings.voice_no_response_end}" in h.order
        assert "delete_room" in h.order

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    call = h.call(inbound_id(api))
    assert call.status == CallStatus.finalizada and call.ended_reason == "no_response"
    assert sleep.alive() == []      # la ventana terminó: nada quedó agendado


def test_dtmf_restarts_the_window(api, admin, client, monkeypatch):
    """Una tecla marcada (reply_keys) resetea la ventana: el aviso vuelve a empezar en vez de
    seguir con el calendario de la ventana vieja."""
    attention_agent(admin, client)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick()
        sleep.expect(7.0)
        await tick()
        assert REMINDER in h.order
        h.session.agent.reply_keys("1")     # marcó una tecla: ventana nueva
        await tick()
        assert sleep.alive() == [7.0]       # el gap de 8 murió con la ventana vieja
        sleep.expect(7.0)
        await tick()
        assert h.order.count(REMINDER) == 2
        sleep.expect(8.0)
        await tick()
        sleep.expect(15.0)
        await tick(10)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "no_response"


def test_customer_transcript_restarts_the_window(api, admin, client, monkeypatch):
    """Una transcripción final con texto resetea la ventana (on_transcript)."""
    attention_agent(admin, client)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick()
        sleep.expect(7.0)
        await tick()
        assert REMINDER in h.order
        h.session.handlers["user_input_transcribed"](
            SimpleNamespace(transcript="Sí, estoy", is_final=True))
        await tick()
        assert sleep.alive() == [7.0]       # ventana nueva
        h.ctx.room.leave(CUSTOMER)          # corto el cliente: el resto no importa

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "customer_hangup"
    assert h.order.count(REMINDER) == 1


@pytest.mark.parametrize("extra", [{}, {"turn_attention": {"enabled": False, "reminder_after_ms": 3000}}])
def test_attention_off_changes_nothing(api, admin, client, monkeypatch, extra):
    """Sin el bloque (o con enabled=false): cero watchdog, cero handler de STT, cero avisos."""
    add_agent(admin, client, **extra)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick(8)
        assert sleep.alive() == [] and "user_transcription_timeout" not in h.session.handlers
        assert not [x for x in h.order if "¿Me escuchás" in x or "No te escucho bien" in x]
        h.ctx.room.leave(CUSTOMER)

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "customer_hangup"


def test_loadtest_never_creates_the_watchdog(api, admin, client, monkeypatch):
    """En el loadtest no se crea (metadata, como handoff): los avisos contaminarían la medición
    de capacidad."""
    agent = attention_agent(admin, client)
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.loadtest)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick(8)
        assert sleep.alive() == [] and "user_transcription_timeout" not in h.session.handlers
        assert not [x for x in h.order if "¿Me escuchás" in x or "No te escucho bien" in x]

    asyncio.run(h.run({"conversation_id": conversation_id, "loadtest": True}, during=during))
    assert h.call(conversation_id).status in (CallStatus.finalizada, CallStatus.en_curso)


def test_attention_says_do_not_touch_the_recording(api, admin, client, monkeypatch):
    """Con record_audio, el aviso suspende el tee del agente (_rec_suspend): su audio no se graba
    ni pisa el turno pendiente (docs/features/ATENCION_TURNO.md, "Grabación")."""
    attention_agent(admin, client, record_audio=True)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)
    seen = {}
    real_say = FakeSession.say

    def spy_say(text, **kw):
        if text.startswith(settings.voice_no_response_reminder):
            seen["suspend"] = h.session.agent._rec_suspend
        return real_say(h.session, text, **kw)

    async def during(h):
        monkeypatch.setattr(h.session, "say", spy_say)
        await tick()
        sleep.expect(7.0)
        await tick()
        assert seen["suspend"] == 1       # mientras suena el aviso, el tee está suspendido
        sleep.expect(8.0)
        await tick()
        sleep.expect(15.0)
        await tick(10)
        assert h.session.agent._rec_suspend == 0

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    conversation_id = inbound_id(api)
    assert h.call(conversation_id).ended_reason == "no_response"
    # Los avisos no fabricaron grabaciones ni quedaron asociadas a ningún mensaje.
    assert api.engine.store.get(conversation_id).messages[0].recording is None
    assert list((settings.call_recordings_dir / conversation_id).glob("*")) == []


def test_transcription_timeout_asks_to_repeat_and_consumes_the_budget(api, admin, client, monkeypatch):
    """STT vacío (VAD con voz, sin texto): pide que repita, consume presupuesto y no toca la
    ventana: el aviso agendado sale igual, con el texto de insistencia, y el cierre a los 30."""
    attention_agent(admin, client)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick()
        h.session.handlers["user_transcription_timeout"](SimpleNamespace(speech_duration=1.2))
        await tick()
        assert f"say:{settings.voice_no_response_stt}" in h.order
        sleep.expect(7.0)      # la ventana no se movió
        await tick()
        assert f"say:{settings.voice_no_response_second_no_areas}" in h.order
        sleep.expect(23.0)      # presupuesto agotado: cierre a los 30
        await tick(10)
        assert f"say:{settings.voice_no_response_end}" in h.order

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "no_response"


def test_customer_hangup_during_a_reminder_wins(api, admin, client, monkeypatch):
    """El cliente corta mientras suena el aviso: gana su corte y el watchdog no dispara nada más."""
    attention_agent(admin, client)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick()
        sleep.expect(7.0)
        await tick()
        assert REMINDER in h.order
        h.ctx.room.leave(CUSTOMER)
        await tick(4)
        assert f"say:{settings.voice_no_response_end}" not in h.order

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "customer_hangup"
    assert sleep.alive() == []      # finalize canceló lo que quedó agendado


def test_end_transfer_without_a_resolvable_area_hangs_up(api, admin, client, monkeypatch):
    """on_end=transfer con el área desactivada después de guardar (no queda en handoff_areas):
    cierra igual, con no_response, sin intentar la derivación."""
    area = add_area(admin, client)
    attention_agent(admin, client, area=area, turn_attention={**ATTENTION, "on_end": "transfer"})
    r = admin.patch(f"{V1}/handoff-areas/{area}", json={"active": False})
    assert r.status_code == 200, r.text
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch)

    async def during(h):
        await tick()
        sleep.expect(7.0)
        await tick()
        sleep.expect(8.0)
        await tick()
        sleep.expect(15.0)
        await tick(10)
        assert f"say:{settings.voice_no_response_end}" in h.order

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "no_response"
    assert h.line is None      # nunca se armó el lado de LiveKit de una derivación


def test_end_transfer_passes_to_the_area(api, admin, client, monkeypatch):
    """on_end=transfer con área: al vencer, avisa y pasa la llamada al área configurada."""
    area = add_area(admin, client)
    attention_agent(admin, client, area=area, turn_attention={**ATTENTION, "on_end": "transfer"})
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("dtmf", "PERSON", "2")])

    async def during(h):
        await tick()
        sleep.expect(7.0)
        await tick()
        sleep.expect(8.0)
        await tick()
        sleep.expect(15.0)
        for _ in range(100):      # aviso de cierre y derivación: el FakeLine mueve sus eventos
            if h.line is not None and any(x[0] == "connect" for x in h.line.log):
                break
            await tick(2)
        assert f"say:{settings.voice_no_response_end}" in h.order
        assert h.line is not None and ("dial", "+5493511111111") in h.line.log

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason != "no_response"      # derivó, no cortó el watchdog
    with api.sessions() as s:
        assert s.scalars(select(HandoffLeg).where(HandoffLeg.result == "connected")).one()


def test_agent_back_from_a_transfer_rearms_the_window(api, admin, client, monkeypatch):
    """Derivación conectada que termina porque cortó la persona del equipo (on_person_hangup=resume):
    vuelve el agente y, si quien llamó no habla, salen los avisos y el corte por no_response."""
    area = add_area(admin, client)
    attention_agent(admin, client, area=area)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("left", "PERSON")])

    async def during(h):
        await tick()
        await h.session.agent.on_handoff("Ventas", False)
        assert sleep.alive() == [7.0]       # ventana nueva desde la vuelta del agente
        sleep.expect(7.0)
        await tick()
        sleep.expect(8.0)
        await tick()
        sleep.expect(15.0)
        await tick(10)
        assert f"say:{settings.voice_no_response_end}" in h.order

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason == "no_response"
    with api.sessions() as s:
        assert s.scalars(select(HandoffLeg).where(HandoffLeg.result == "connected")).one()


@pytest.mark.parametrize("how", ["customer_hung_up", "end"])
def test_transfer_that_ends_the_call_does_not_rearm(api, admin, client, monkeypatch, how):
    """Si durante la derivación corta quien llamó, o la persona del equipo corta con
    on_person_hangup=end (el agente se despide y cuelga), la ventana no se arma."""
    area = add_area(admin, client)
    if how == "end":
        r = admin.patch(f"{V1}/handoff-areas/{area}", json={"on_person_hangup": "end"})
        assert r.status_code == 200, r.text
    attention_agent(admin, client, area=area)
    sleep = StepSleep()
    monkeypatch.setattr(worker, "ATTENTION_SLEEP", sleep)
    who = CUSTOMER if how == "customer_hung_up" else "PERSON"
    h = Harness(api, monkeypatch, script=OPERATORS, connected=[("left", who)])

    async def during(h):
        await tick()
        await h.session.agent.on_handoff("Ventas", False)
        await tick()
        assert sleep.alive() == []

    asyncio.run(h.run({}, attributes=inbound_attributes(), during=during))
    assert h.call(inbound_id(api)).ended_reason != "no_response"


def test_a_saved_definition_with_call_summary_email_still_validates(workflow):
    """Se quitó el resumen por email: la definición guardada valida y el campo extra se ignora."""
    from app.conversation.models import Workflow

    w = Workflow.model_validate({**workflow.model_dump(), "call_summary_email": True})
    assert not hasattr(w, "call_summary_email")


def test_the_call_does_not_leave_a_summary_email_pending(api, admin, client, mock_api_url, monkeypatch):  # noqa: F811
    always_agent(admin, client, mock_api_url)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run({}, attributes=inbound_attributes()))
    with api.sessions() as s:
        assert s.get(CallRow, inbound_id(api)).summary_email is None


# --- Llamada de WhatsApp por QR (metadata `wa_qr`, contrato D de services/calls.start_wa_qr) -----------------

BRIDGE = "wa-abcd1234"


def wa_qr_call(api, agent, client, **extra) -> tuple[str, dict]:
    conversation_id = seed_call(api, agent["id"], client["id"], CallMode.entrante, CALLER)
    return conversation_id, {"conversation_id": conversation_id, "wa_qr": True, "caller": CALLER,
                             "join_timeout_seconds": 5, "max_duration_seconds": 600, "handoff": True, **extra}


def test_wa_qr_waits_for_the_bridge_then_runs_pre_call_without_dialing(api, agent, client, monkeypatch):
    conversation_id, metadata = wa_qr_call(api, agent, client)
    h = Harness(api, monkeypatch)
    h.on_pre_call(monkeypatch)
    log = h.log

    async def wait_for_participant(self):
        log.append("wait_for_participant")
        return self.room.join(BRIDGE)

    monkeypatch.setattr(FakeCtxClass, "wait_for_participant", wait_for_participant)
    asyncio.run(h.run(metadata))

    assert "create_sip_participant" not in h.order
    assert h.order.index("wait_for_participant") < h.order.index("pre_call") < h.order.index("session.start")
    assert h.order[-1] == "say:Hola María Gómez, soy Ana."
    call = h.call(conversation_id)
    assert call.mode == CallMode.entrante and call.started_at     # llegó a en_curso (finalize corrió después)
    got = identify_requests()
    assert json.loads(got[0]["body"])["from"] == CALLER      # {{call.phone}}: quien llama, de `caller`


def test_wa_qr_arms_the_minute_cut_and_the_max_duration(api, admin, client, monkeypatch):
    agent = add_agent(admin, client)
    conversation_id, metadata = wa_qr_call(api, agent, client)
    monkeypatch.setattr(settings, "quota_check_seconds", 7777)
    h = Harness(api, monkeypatch)
    seen: list[str] = []

    async def during(h):
        seen.extend(t.get_coro().__name__ for t in asyncio.all_tasks())

    asyncio.run(h.run(metadata, during=during))
    assert "quota_watchdog" in seen and "duration_limit" in seen
    assert "create_sip_participant" not in h.order


def test_wa_qr_bridge_that_never_joins_fails_with_wa_join_timeout(api, admin, client, monkeypatch):
    agent = add_agent(admin, client)
    conversation_id, metadata = wa_qr_call(api, agent, client, join_timeout_seconds=0.01)

    async def never(self):
        await asyncio.Event().wait()

    monkeypatch.setattr(FakeCtxClass, "wait_for_participant", never)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run(metadata))
    call = h.call(conversation_id)
    assert (call.status, call.ended_reason) == (CallStatus.fallida, "wa_join_timeout")
    assert "session.start" not in h.order and h.ctx.reason == "wa_join_timeout"


def test_wa_qr_timeout_keeps_the_reason_of_a_call_already_closed(api, admin, client, monkeypatch):
    # call_end (missed) ya la dejo fallida: el timeout del worker no la pisa.
    agent = add_agent(admin, client)
    conversation_id, metadata = wa_qr_call(api, agent, client, join_timeout_seconds=0.01)
    with api.sessions() as s:
        call_service.update_call(s, conversation_id, status=CallStatus.fallida, ended_reason="wa_missed")

    async def never(self):
        await asyncio.Event().wait()

    monkeypatch.setattr(FakeCtxClass, "wait_for_participant", never)
    h = Harness(api, monkeypatch)
    asyncio.run(h.run(metadata))
    call = h.call(conversation_id)
    assert (call.status, call.ended_reason) == (CallStatus.fallida, "wa_missed")
    assert not call.error


def test_wa_qr_customer_hangup_ends_as_a_normal_call(api, admin, client, monkeypatch):
    agent = add_agent(admin, client)
    conversation_id, metadata = wa_qr_call(api, agent, client)
    h = Harness(api, monkeypatch)

    async def during(h):
        h.ctx.room.leave(next(iter(h.ctx.room.remote_participants)))

    asyncio.run(h.run(metadata, during=during))
    call = h.call(conversation_id)
    assert (call.status, call.ended_reason) == (CallStatus.finalizada, "customer_hangup")
