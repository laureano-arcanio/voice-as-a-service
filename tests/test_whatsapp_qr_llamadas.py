"""Llamadas de voz de WhatsApp por QR (docs/features/WHATSAPP_QR.md, "Llamadas"): decision de la app ante la oferta
del sidecar (contrato A), fin sin conexion (contrato B), minutos, aislamiento entre clientes y apagado.
LiveKit simulado en su borde (`api.dispatched`); el sidecar y el puente no participan. Con TEST_DB_DSN (Postgres)
todo el modulo corre contra esa base y se prueban tambien los locks de concurrencia."""
import os
import threading

import jwt
import pytest
from sqlalchemy import select

from app.config import settings
from app.models import (
    ACTIVE_CALL_STATUSES,
    BlockedNumber,
    CallMode,
    CallRow,
    CallStatus,
    ConversationRow,
    WaAccount,
)
from app.services import calls as calls_service
from app.services import livekit, quota
from app.whatsapp import qr

from .test_api import V1, admin, make_agent, make_client  # noqa: F401  (fixture admin)
from .test_whatsapp_qr import (
    EVENT_HEADERS,
    client_admin_for,
    create_qr,
    sidecar,  # noqa: F401  (fixture)
)

OFFER = "/internal/wa-qr/calls/offer"
CALLER = "5493515550001"


@pytest.fixture
def sessions(tmp_path, _esquema_tpl):
    """SQLite fresco o, con TEST_DB_DSN, esa base de Postgres con el esquema recreado."""
    from app.db import Base, make_engine, make_sessions

    from .conftest import sqlite_fresco

    dsn = os.getenv("TEST_DB_DSN")
    if dsn:
        engine = make_engine(dsn)
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
    else:
        engine = sqlite_fresco(tmp_path / "app.db", _esquema_tpl)
    yield make_sessions(engine)
    engine.dispose()


@pytest.fixture(autouse=True)
def calls_on(monkeypatch):
    monkeypatch.setattr(settings, "wa_qr_calls_enabled", True)
    monkeypatch.setattr(settings, "wa_qr_max_calls", 1)
    monkeypatch.setattr(settings, "livekit_url", "ws://livekit.test:7880")
    monkeypatch.setattr(settings, "livekit_api_key", "devkey")
    monkeypatch.setattr(settings, "livekit_api_secret", "devsecret-con-largo-suficiente-123456")
    deleted: list[str] = []

    async def fake_delete(room):
        deleted.append(room)
        return True

    monkeypatch.setattr(livekit, "delete_room", fake_delete)
    return deleted


def offer_body(account, caller=CALLER, **extra):
    return {"session_id": account["phone_number_id"], "call_id": "WACALL1", "from": caller, "is_video": False,
            "is_group": False, **extra}


def post_offer(api, account, headers=EVENT_HEADERS, **extra):
    return api.client.post(OFFER, json=offer_body(account, **extra), headers=headers)


def make_account(api, admin, slug="acme", answer=True, name="QR", **tier_limits):
    """Cliente con su agente y una cuenta QR conectada; con `answer`, atiende llamadas (por la API del cliente)."""
    c = make_client(admin, slug=slug, max_wa_qr_accounts=5, **tier_limits)
    agent = make_agent(admin, c, template="demo_booking")
    acc = create_qr(admin, c, agent, name=name)
    event = {"session_id": acc["phone_number_id"], "type": "connection", "status": "connected",
             "phone": "54935" + str(abs(hash(slug)) % 10**7).zfill(7)}
    assert api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS).status_code == 204
    if answer:
        owner = client_admin_for(admin, c)
        r = owner.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"answer_calls": True})
        assert r.status_code == 200 and r.json()["answer_calls"] is True, r.text
    return c, agent, acc


def calls_of(api, account_id=None):
    with api.sessions() as s:
        q = select(CallRow).where(CallRow.wa_account_id.is_not(None))
        if account_id:
            q = q.where(CallRow.wa_account_id == account_id)
        return list(s.scalars(q))


# ---------- atiende ----------

def test_atiende_y_registra_como_entrante(api, admin, sidecar):
    c, agent, acc = make_account(api, admin)
    r = post_offer(api, acc)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["action"] == "accept" and out["livekit_url"] == "ws://livekit.test:7880"
    assert out["room"] == f"call-{out['conversation_id']}" and 0 < out["max_seconds"] <= settings.call_max_duration_seconds
    [call] = calls_of(api)
    assert (call.conversation_id, call.client_id, call.mode, call.phone) == (
        out["conversation_id"], c["id"], CallMode.entrante, f"+{CALLER}")
    assert call.wa_account_id == acc["id"] and call.phone_number_id is None and call.answered_by == "agent"
    assert call.status == CallStatus.pendiente
    # Metadata del worker (contrato D): nunca `phone` (marcaria por SIP); el que llama va en `caller`.
    [meta] = api.dispatched
    assert "phone" not in meta
    assert meta == {"conversation_id": out["conversation_id"], "wa_qr": True, "caller": f"+{CALLER}",
                    "join_timeout_seconds": settings.wa_qr_call_join_seconds,
                    "max_duration_seconds": out["max_seconds"], "handoff": True}
    # El token sirve solo para esa room, con la identidad del puente.
    claims = jwt.decode(out["token"], settings.livekit_api_secret, algorithms=["HS256"], options={"verify_aud": False})
    assert claims["video"]["room"] == out["room"] and claims["video"]["roomJoin"] is True
    assert claims["sub"] == f"wa-{out['conversation_id'][:8]}"
    with api.sessions() as s:
        assert s.get(ConversationRow, out["conversation_id"]).agent_id == agent["id"]
    # Aparece como WhatsApp (QR) en la lista y el detalle.
    admin_calls = admin.get(f"{V1}/calls").json()["items"]
    assert [i["via"] for i in admin_calls if i["id"] == out["conversation_id"]] == ["whatsapp_qr"]
    assert admin.get(f"{V1}/calls/{out['conversation_id']}").json()["call"]["via"] == "whatsapp_qr"


def test_la_regla_de_ruteo_elige_el_agente(api, admin, sidecar):
    c, _, acc = make_account(api, admin)
    r = admin.post(f"{V1}/agents", json={"client_id": c["id"], "name": "Otro"})
    assert r.status_code == 201, r.text
    other = r.json()
    owner = client_admin_for(admin, c)
    r = owner.put(f"{V1}/whatsapp/accounts/{acc['id']}/routes", json=[{"agent_id": other["id"], "contacts": [CALLER]}])
    assert r.status_code == 200, r.text
    out = post_offer(api, acc).json()
    with api.sessions() as s:
        assert s.get(ConversationRow, out["conversation_id"]).agent_id == other["id"]


def test_el_tope_de_duracion_es_lo_que_queda_del_plan(api, admin, sidecar):
    _, _, acc = make_account(api, admin, inbound_minutes=3)
    assert post_offer(api, acc).json()["max_seconds"] == 180


# ---------- ignore ----------

@pytest.mark.parametrize("extra,reason", [({"is_group": True}, "group"), ({"is_video": True}, "video")])
def test_ignora_grupos_y_video(api, admin, sidecar, extra, reason):
    _, _, acc = make_account(api, admin)
    assert post_offer(api, acc, **extra).json() == {"action": "ignore", "reason": reason}
    assert calls_of(api) == [] and api.dispatched == []


def test_ignora_con_la_opcion_apagada(api, admin, sidecar):
    _, _, acc = make_account(api, admin, answer=False)
    assert post_offer(api, acc).json() == {"action": "ignore", "reason": "answer_calls_off"}
    assert calls_of(api) == [] and api.dispatched == []


def test_ignora_si_la_atiende_el_dueno_o_esta_desconectada_o_inactiva(api, admin, sidecar):
    c, _, acc = make_account(api, admin)
    owner = client_admin_for(admin, c)
    assert owner.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"attendance": "owner"}).status_code == 200
    assert post_offer(api, acc).json()["reason"] == "attendance_owner"
    assert owner.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"attendance": "agent"}).status_code == 200
    event = {"session_id": acc["phone_number_id"], "type": "connection", "status": "disconnected"}
    api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)
    assert post_offer(api, acc).json()["reason"] == "disconnected"
    with api.sessions() as s:
        row = s.get(WaAccount, acc["id"])
        row.status, row.active = "connected", False
        s.commit()
    assert post_offer(api, acc).json()["reason"] == "account_inactive"
    assert calls_of(api) == [] and api.dispatched == []


def test_ignora_una_cuenta_archivada_y_una_sesion_desconocida(api, admin, sidecar):
    c, _, acc = make_account(api, admin)
    owner = client_admin_for(admin, c)
    assert owner.post(f"{V1}/whatsapp/accounts/{acc['id']}/archive").status_code == 204
    assert post_offer(api, acc).json() == {"action": "ignore", "reason": "no_account"}
    ghost = {"phone_number_id": "qr" + "0" * 30}
    assert post_offer(api, ghost).json()["reason"] == "no_account"
    assert calls_of(api) == []


def test_cuenta_con_el_agente_archivado_se_ignora(api, admin, sidecar):
    c, agent, acc = make_account(api, admin)
    with api.sessions() as s:
        from app.db import utcnow
        from app.models import Agent
        s.get(Agent, agent["id"]).archived_at = utcnow()
        s.commit()
    assert post_offer(api, acc).json()["reason"] == "agent_unavailable"
    assert api.dispatched == []


# ---------- rechazada (con registro) ----------

def test_numero_bloqueado_queda_rechazada(api, admin, sidecar):
    c, _, acc = make_account(api, admin)
    with api.sessions() as s:
        s.add(BlockedNumber(client_id=c["id"], phone=f"+{CALLER}"))
        s.commit()
    out = post_offer(api, acc).json()
    assert out["action"] == "ignore" and out["reason"] == "blocked_number"
    [call] = calls_of(api)
    assert call.status == CallStatus.rechazada and call.ended_reason == "blocked_number" and api.dispatched == []


def test_sin_minutos_queda_rechazada(api, admin, sidecar):
    _, _, acc = make_account(api, admin, inbound_minutes=0)
    out = post_offer(api, acc).json()
    assert out["action"] == "ignore" and out["reason"] == "inbound_minutes"
    [call] = calls_of(api)
    assert call.status == CallStatus.rechazada and call.ended_reason == "inbound_minutes"
    assert api.dispatched == []


def test_una_llamada_a_la_vez_por_cuenta_y_tope_global(api, admin, sidecar):
    _, _, a1 = make_account(api, admin, slug="uno")
    _, _, a2 = make_account(api, admin, slug="dos")
    assert post_offer(api, a1).json()["action"] == "accept"
    # La misma cuenta: ocupada. Otra cuenta: el tope global es 1.
    assert post_offer(api, a1).json()["reason"] == "wa_qr_busy"
    assert post_offer(api, a2).json()["reason"] == "wa_qr_capacity"
    states = sorted((c.wa_account_id, c.status, c.ended_reason) for c in calls_of(api))
    assert sorted(states) == sorted([(a1["id"], CallStatus.pendiente, ""), (a1["id"], CallStatus.rechazada, "wa_qr_busy"),
                                     (a2["id"], CallStatus.rechazada, "wa_qr_capacity")])
    assert len(api.dispatched) == 1
    # Con el tope en 2 la otra cuenta entra.
    settings.wa_qr_max_calls = 2
    try:
        assert post_offer(api, a2).json()["action"] == "accept"
    finally:
        settings.wa_qr_max_calls = 1


def test_falla_el_despacho(api, admin, sidecar, monkeypatch):
    _, _, acc = make_account(api, admin)

    async def boom(room, metadata):
        raise RuntimeError("livekit caido")

    monkeypatch.setattr(livekit, "dispatch_call", boom)
    out = post_offer(api, acc).json()
    assert out["action"] == "ignore" and out["reason"] == "dispatch_failed"
    [call] = calls_of(api)
    assert call.status == CallStatus.fallida and call.ended_reason == "dispatch_failed"


def test_las_llamadas_qr_no_ocupan_canales_de_anura(api, admin, sidecar):
    _, _, acc = make_account(api, admin)
    with api.sessions() as s:
        before = quota.busy_channels(s)
    assert post_offer(api, acc).json()["action"] == "accept"
    with api.sessions() as s:
        assert quota.busy_channels(s) == before
        assert quota.active_calls(s, acc["client_id"]) == 1     # si cuentan para la concurrencia del cliente


# ---------- call_end ----------

def end_event(acc, conversation_id, reason="missed"):
    return {"session_id": acc["phone_number_id"], "type": "call_end", "conversation_id": conversation_id,
            "reason": reason}


def post_end(api, event):
    return api.client.post("/internal/wa-qr/events", json=event, headers=EVENT_HEADERS)


def test_call_end_cierra_la_que_no_conecto_y_es_idempotente(api, admin, sidecar, calls_on):
    _, _, acc = make_account(api, admin)
    out = post_offer(api, acc).json()
    assert post_end(api, end_event(acc, out["conversation_id"])).status_code == 204
    [call] = calls_of(api)
    assert call.status == CallStatus.fallida and call.ended_reason == "wa_missed" and call.ended_at is not None
    assert calls_on == [out["room"]]
    # Repetido (o con otro motivo): no cambia nada ni vuelve a cerrar la room.
    assert post_end(api, end_event(acc, out["conversation_id"], "shutdown")).status_code == 204
    assert calls_of(api)[0].ended_reason == "wa_missed" and calls_on == [out["room"]]
    # Libera el lugar.
    assert post_offer(api, acc).json()["action"] == "accept"


def test_call_end_no_toca_una_en_curso_ni_de_otra_sesion(api, admin, sidecar, calls_on):
    _, _, a1 = make_account(api, admin, slug="uno")
    _, _, a2 = make_account(api, admin, slug="dos")
    out = post_offer(api, a1).json()
    # De la sesion de otro cliente: nada.
    assert post_end(api, end_event(a2, out["conversation_id"])).status_code == 204
    assert calls_of(api)[0].status == CallStatus.pendiente and calls_on == []
    # En curso: el worker cierra por la salida del participante.
    with api.sessions() as s:
        s.get(CallRow, out["conversation_id"]).status = CallStatus.en_curso
        s.commit()
    assert post_end(api, end_event(a1, out["conversation_id"], "bridge_failed")).status_code == 204
    assert calls_of(api)[0].status == CallStatus.en_curso and calls_on == []


def test_call_end_con_motivo_desconocido_o_conversacion_ajena(api, admin, sidecar, calls_on):
    _, _, acc = make_account(api, admin)
    out = post_offer(api, acc).json()
    assert post_end(api, end_event(acc, out["conversation_id"], "otra_cosa")).status_code == 204
    assert post_end(api, end_event(acc, "no-existe")).status_code == 204
    assert post_end(api, {"session_id": acc["phone_number_id"], "type": "call_end"}).status_code == 204
    assert calls_of(api)[0].status == CallStatus.pendiente and calls_on == []


# ---------- seguridad ----------

def test_oferta_sin_token_o_por_cloudflare_es_404(api, admin, sidecar):
    _, _, acc = make_account(api, admin)
    assert api.client.post(OFFER, json=offer_body(acc)).status_code == 404
    assert post_offer(api, acc, headers={"Authorization": "Bearer otro"}).status_code == 404
    assert post_offer(api, acc, headers={**EVENT_HEADERS, "cf-connecting-ip": "1.2.3.4"}).status_code == 404
    assert calls_of(api) == [] and api.dispatched == []


def test_oferta_con_cuerpo_invalido_es_400(api, admin, sidecar):
    _, _, acc = make_account(api, admin)
    for body in ({}, {**offer_body(acc), "from": "abc"}, {**offer_body(acc), "session_id": "x"}, [1]):
        assert api.client.post(OFFER, json=body, headers=EVENT_HEADERS).status_code == 400


def test_cada_oferta_usa_el_cliente_de_su_sesion(api, admin, sidecar):
    """El cliente sale de la sesion en la base: los minutos y el agente son los de ese cliente, no los de otro."""
    _, _, sin = make_account(api, admin, slug="sin", inbound_minutes=0)
    ca, agent_a, con = make_account(api, admin, slug="con")
    assert post_offer(api, sin).json()["reason"] == "inbound_minutes"
    out = post_offer(api, con).json()
    assert out["action"] == "accept"
    with api.sessions() as s:
        assert s.get(CallRow, out["conversation_id"]).client_id == ca["id"]
        assert s.get(ConversationRow, out["conversation_id"]).agent_id == agent_a["id"]


def test_answer_calls_de_otro_cliente_da_404_y_el_dueno_no_lo_cambia_a_una_no_qr(api, admin, sidecar):
    c1, _, acc = make_account(api, admin, slug="uno", answer=False)
    c2 = make_client(admin, slug="dos", max_wa_qr_accounts=5)
    other = client_admin_for(admin, c2)
    assert other.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"answer_calls": True}).status_code == 404
    with api.sessions() as s:
        assert s.get(WaAccount, acc["id"]).answer_calls is False


def test_patch_answer_calls_exige_cuenta_qr_y_llamadas_habilitadas(api, admin, sidecar, monkeypatch):
    c, agent, acc = make_account(api, admin, answer=False)
    owner = client_admin_for(admin, c)
    assert owner.get(f"{V1}/whatsapp/config").json()["qr_calls"] is True
    monkeypatch.setattr(settings, "wa_qr_calls_enabled", False)
    assert owner.get(f"{V1}/whatsapp/config").json()["qr_calls"] is False
    r = owner.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"answer_calls": True})
    assert (r.status_code, r.json()["code"]) == (409, "calls_disabled")
    # Apagar siempre se permite.
    assert owner.patch(f"{V1}/whatsapp/accounts/{acc['id']}", json={"answer_calls": False}).status_code == 200
    monkeypatch.setattr(settings, "wa_qr_calls_enabled", True)
    # Una cuenta que no es QR.
    r = admin.post(f"{V1}/whatsapp/accounts", json={
        "client_id": c["id"], "agent_id": agent["id"], "phone_number_id": "123456", "waba_id": "999",
        "display_phone_number": "+54 351 555 0000", "name": "Meta"})
    assert r.status_code == 201, r.text
    r = owner.patch(f"{V1}/whatsapp/accounts/{r.json()['id']}", json={"answer_calls": True})
    assert (r.status_code, r.json()["code"]) == (409, "account_is_not_qr")


# ---------- apagado: nada nuevo corre ----------

def test_apagado_la_oferta_es_404_y_call_end_no_escribe(api, admin, sidecar, monkeypatch, calls_on):
    _, _, acc = make_account(api, admin)
    out = post_offer(api, acc).json()      # una pendiente creada con las llamadas prendidas
    monkeypatch.setattr(settings, "wa_qr_calls_enabled", False)
    # Aunque la cuenta tenga answer_calls: la oferta no existe y no se escribe nada.
    assert post_offer(api, acc).status_code == 404
    assert len(calls_of(api)) == 1 and len(api.dispatched) == 1
    assert post_end(api, end_event(acc, out["conversation_id"])).status_code == 204
    [call] = calls_of(api)
    assert call.status == CallStatus.pendiente and call.ended_reason == "" and calls_on == []


def test_apagado_de_fabrica_el_default_es_false(monkeypatch):
    assert type(settings).model_fields["wa_qr_calls_enabled"].default is False
    monkeypatch.setattr(settings, "wa_qr_enabled", True)
    assert qr.calls_enabled() is True
    monkeypatch.setattr(settings, "wa_qr_enabled", False)
    assert qr.calls_enabled() is False


# ---------- concurrencia (Postgres) ----------

pg = pytest.mark.skipif(not os.getenv("TEST_DB_DSN"), reason="TEST_DB_DSN (Postgres) no definido: sin advisory locks")


def _offers_en_paralelo(api, sessions_ids):
    """Una oferta por hilo, cada una con su sesion de base; las dos llegan a `admit` a la vez."""
    barrier = threading.Barrier(len(sessions_ids))
    real_admit = quota.admit
    results: list = [None] * len(sessions_ids)
    errors: list[BaseException] = []

    def admit_juntas(*a, **kw):
        barrier.wait(timeout=10)
        return real_admit(*a, **kw)

    def run(i, sid):
        try:
            with api.sessions() as s:
                results[i] = calls_service.decide_wa_qr(s, api.engine, sid, CALLER, False, False)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    quota.admit = admit_juntas
    try:
        threads = [threading.Thread(target=run, args=(i, sid)) for i, sid in enumerate(sessions_ids)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)
    finally:
        quota.admit = real_admit
    assert not errors, errors
    return results


@pg
def test_dos_ofertas_de_clientes_distintos_con_un_lugar(api, admin, sidecar):
    _, _, a1 = make_account(api, admin, slug="uno")
    _, _, a2 = make_account(api, admin, slug="dos")
    results = _offers_en_paralelo(api, [a1["phone_number_id"], a2["phone_number_id"]])
    assert sorted(r.action for r in results) == ["accept", "ignore"]
    assert [r.reason for r in results if r.action == "ignore"] == ["wa_qr_capacity"]
    with api.sessions() as s:
        active = s.scalars(select(CallRow).where(CallRow.wa_account_id.is_not(None),
                                                 CallRow.status.in_(ACTIVE_CALL_STATUSES))).all()
        assert len(active) == 1


@pg
def test_dos_ofertas_de_la_misma_cuenta_con_lugar_de_sobra(api, admin, sidecar):
    _, _, acc = make_account(api, admin)
    settings.wa_qr_max_calls = 5
    try:
        results = _offers_en_paralelo(api, [acc["phone_number_id"]] * 2)
    finally:
        settings.wa_qr_max_calls = 1
    assert sorted(r.action for r in results) == ["accept", "ignore"]
    assert [r.reason for r in results if r.action == "ignore"] == ["wa_qr_busy"]
