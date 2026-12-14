"""Transferencia de punta a punta contra el Anura falso (`make e2e-sip`, docs/features/EQUIPO_TELEFONIA.md).

Corre el codigo real de la derivacion (app/voice/handoff.py: Transfer y RoomLine) sobre el LiveKit, livekit-sip
y nuestro Asterisk aislados, con una base SQLite propia. Sin inferencia: el TTS es un tono, el STT no devuelve
texto (la deteccion de contestador por frases se prueba en tests/test_handoff_transfer.py) y el "agente" es una
pista propia. Casos:

1. Ocupado y despues atiende, marca 1, habla y marca 2: conectada y vuelta a la IA, el cliente sigue en linea.
2. No atiende, atiende y corta durante el whisper, atiende y no marca: no se conecta y el agente vuelve.
3. Cadena (docs/features/EQUIPO_TELEFONIA.md): un area que nadie atiende pasa a otra por `no_answer_area_id`, con la
   musica de espera continua (una sola vez), sin el mensaje de "no pude comunicarte" en el pase, un solo
   `handoff.rerouted`, el whisper con las variables del pre-call solo a la persona y el post-call armado al conectar.
4. Cadena que termina sin conectar: el post-call no se arma y el cliente oye solo el aviso inicial y el mensaje final.
5. Rutas en ciclo: se corta al volver a un area ya visitada.
6. Progreso (tema handoff_status): la persona entra a la room al timbrar y el intento marca `ringing` antes de
   atender; el snapshot final dice conectada, con las fases de cada intento y sin telefonos.
7. "Si nadie atiende" con una persona (`no_answer_member_id`): dos miembros que no atienden y la persona, que marca 1
   (conectada, intento con `no_answer` en el progreso, sin pase de area) o que corta (vuelve el agente).
8. Area con "Conectar al atender" (una centralita): conecta apenas atiende, sin whisper ni 1 ni contestador; el
   pasajero marca 1 y 2 (el interno) y la central falsa los lee y no los devuelve. Con `return_digits="#9"`, el 2
   del pasajero no vuelve a la IA, el worker no reenvia las teclas y la llamada sigue conectada hasta que corta la
   central.
9. Early media (183 con audio y sin contestar nunca): livekit-sip lo da por atendido, asi que con "Conectar al
   atender" el pasajero queda conectado con el IVR central; no cae en el respaldo.
10. Un telefono IP del equipo registrado en nuestro Asterisk (el telefono falso, sin canal de Anura): atiende,
    marca 1 y 2 y el tramo queda como `ip_phone`.
11. Un telefono IP que Asterisk da offline: se saltea sin marcarlo y el area pasa a la siguiente sin el aviso de
    "no pude comunicarte".
"""
import json
import asyncio
import contextlib
import os
import sys
import time
from types import SimpleNamespace

import numpy as np
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, "/e2e")
import smoke

from app.conversation import workflows
from app.conversation.models import AgentWorkflows, PostCallWorkflow
from app.db import Base
from app.models import (
    CallMode,
    Client,
    ConversationRow,
    Event,
    HandoffArea,
    HandoffAreaMember,
    HandoffLeg,
    TeamMember,
    Tier,
)
from app.voice import handoff as transfer
from livekit import api, rtc

TTS_RATE = 24000
CUSTOMER_PHONE = "+5493519999999"   # cualquier otro numero del Anura falso: atiende y habla
PASSENGER_DTMF = "+5493519000002"   # atiende, espera la conexion, marca 1 y 2 (el interno) y espera el corte


def tone(seconds: float, rate: int, hz: int = 440) -> bytes:
    t = np.arange(int(seconds * rate)) / rate
    return (np.sin(2 * np.pi * hz * t) * 8000).astype(np.int16).tobytes()


class ToneStream:
    def __init__(self, seconds: float):
        self.pcm = tone(seconds, TTS_RATE)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __aiter__(self):
        return self._frames()

    async def _frames(self):
        step = TTS_RATE // 10 * 2
        for i in range(0, len(self.pcm), step):
            chunk = self.pcm[i:i + step]
            yield SimpleNamespace(frame=rtc.AudioFrame(chunk, TTS_RATE, 1, len(chunk) // 2))


class SilentVadStream:
    def push_frame(self, frame):
        pass

    def __aiter__(self):
        return self

    async def __anext__(self):
        await asyncio.Event().wait()


class FakeSession:
    """Lo que RoomLine usa de la AgentSession: TTS (un tono), STT (sin texto), VAD, say e input."""

    def __init__(self, voice: transfer.Speaker):
        self.voice = voice
        self.said: list[str] = []
        self.audio_enabled: list[bool] = []
        self.tts = SimpleNamespace(sample_rate=TTS_RATE, synthesize=lambda text: ToneStream(1.5))
        self.stt = SimpleNamespace(recognize=self._recognize)
        self.vad = SimpleNamespace(stream=SilentVadStream)
        self.input = SimpleNamespace(set_audio_enabled=self.audio_enabled.append)

    async def _recognize(self, frames, language=None):
        return SimpleNamespace(alternatives=[])

    def say(self, text, **kw):
        self.said.append(text)
        task = asyncio.ensure_future(self.voice.play(tone(1.0, TTS_RATE, 660)))

        async def wait_for_playout():
            await (await task)
        return SimpleNamespace(wait_for_playout=wait_for_playout)


def setup_db():
    engine = create_engine("sqlite:////tmp/e2e-transfer.db")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as s:
        tier = Tier(name="e2e", unified_minutes=False)
        s.add(tier)
        s.flush()
        client = Client(name="E2E", slug="e2e", tier_id=tier.id)
        s.add(client)
        s.flush()
        areas = {}
        for name, phones in (("Ventas", ["+5493510000002", "+5493510000001"]),
                             ("Posventa", ["+5493510000003", "+5493510000007", "+5493510000006"])):
            area = HandoffArea(client_id=client.id, name=name, ring_seconds=4)
            s.add(area)
            s.flush()
            for i, phone in enumerate(phones):
                member = TeamMember(client_id=client.id, name=f"{name} {i + 1}", phone=phone)
                s.add(member)
                s.flush()
                s.add(HandoffAreaMember(area_id=area.id, member_id=member.id, position=i))
            areas[name] = {"id": area.id, "name": name, "when": "", "schedule": None, "schedule_text": ""}

        def make_area(name: str, phones: list[str], **cols) -> HandoffArea:
            area = HandoffArea(client_id=client.id, name=name, ring_seconds=4, **cols)
            s.add(area)
            s.flush()
            for i, phone in enumerate(phones):
                member = TeamMember(client_id=client.id, name=f"{name} {i + 1}", phone=phone)
                s.add(member)
                s.flush()
                s.add(HandoffAreaMember(area_id=area.id, member_id=member.id, position=i))
            areas[name] = {"id": area.id, "name": name, "when": "", "schedule": None, "schedule_text": ""}
            return area

        def area_with(name: str, people: list[TeamMember], **cols) -> HandoffArea:
            """Un area con personas ya creadas (los telefonos IP del equipo, sin celular)."""
            area = HandoffArea(client_id=client.id, name=name, ring_seconds=4, **cols)
            s.add(area)
            s.flush()
            for i, member in enumerate(people):
                s.add(HandoffAreaMember(area_id=area.id, member_id=member.id, position=i))
            areas[name] = {"id": area.id, "name": name, "when": "", "schedule": None, "schedule_text": ""}
            return area

        # Cadena: Guardia (nadie atiende) -> Central (ocupado y despues atiende); Central dice la nota del pre-call.
        central = make_area("Central", ["+5493510000002", "+5493510000001"],
                            messages={"whisper": "Emergencia de {{area}}. {{nota_operador}}. Marcá 1 para atender."})
        make_area("Guardia", ["+5493510000003"], no_answer_area_id=central.id)
        # Cadena que no conecta: Guardia 2 (nadie atiende) -> Silencio (atiende y no marca 1).
        silencio = make_area("Silencio", ["+5493510000006"])
        make_area("Guardia 2", ["+5493510000003"], no_answer_area_id=silencio.id)
        # Ciclo: A -> B -> A.
        a = make_area("Ciclo A", ["+5493510000003"])
        b = make_area("Ciclo B", ["+5493510000003"], no_answer_area_id=a.id)
        a.no_answer_area_id = b.id
        # Progreso: no atiende (suena) y despues suena 3 s, atiende y marca 1.
        make_area("Timbre", ["+5493510000003", "+5493510000010"])
        # "Si nadie atiende" con una persona: dos que no atienden y despues ella (marca 1, o corta).
        for name, phone in (("Respaldo", "+5493510000001"), ("Respaldo corta", "+5493510000007")):
            backup = TeamMember(client_id=client.id, name=f"{name} guardia", phone=phone)
            s.add(backup)
            s.flush()
            make_area(name, ["+5493510000003", "+5493510000003"], no_answer_member_id=backup.id)
        # Centralita: un solo miembro que atiende y lee el interno, con la tecla de vuelta fuera de los digitos.
        make_area("Centralita", ["+5493510000011"], connect_on_answer=True, return_digits="#9")
        # Early media: una central que manda 183 y su IVR y nunca contesta; si no atiende, respaldo a una persona.
        repuesto = make_area("Respaldo early media", ["+5493510000001"])
        make_area("Early media", ["+5493510000012"], connect_on_answer=True, no_answer_area_id=repuesto.id)
        # Telefonos IP del equipo (docs/features/TELEFONOS_IP.md): tel000000000001 es el telefono falso del e2e
        # (registrado: atiende, marca 1 y 2); tel000000000002 esta en el archivo de cuentas y no registra nunca,
        # asi que Asterisk lo da offline y la derivacion lo saltea.
        ip_ok = TeamMember(client_id=client.id, name="Telefono IP", ip_phone_user="tel000000000001")
        ip_off = TeamMember(client_id=client.id, name="Telefono IP apagado", ip_phone_user="tel000000000002")
        s.add_all([ip_ok, ip_off])
        s.flush()
        respaldo_ip = make_area("Respaldo telefono", ["+5493510000001"])
        area_with("Telefono IP", [ip_ok])
        area_with("Telefono IP apagado", [ip_off], no_answer_area_id=respaldo_ip.id)
        s.commit()
        return sessions, client.id, areas


async def call_with_customer(lk, trunk_id, name: str, passenger: str = CUSTOMER_PHONE):
    """Room con el "agente" (pista de voz propia) y el cliente ya atendido."""
    room = rtc.Room()
    token = (api.AccessToken(smoke.KEY, smoke.SECRET).with_identity("agente")
             .with_grants(api.VideoGrants(room_join=True, room=name)).to_jwt())
    await room.connect(smoke.URL, token)
    voice = transfer.Speaker("agente", TTS_RATE)
    await voice.publish(room)
    result, status, _ = await smoke.dial(lk, trunk_id, name, passenger, "cliente", ring=8)
    assert result == "answered", (result, status)
    deadline = time.monotonic() + 5
    while not any(p.identity == "cliente" and p.track_publications for p in room.remote_participants.values()):
        if time.monotonic() > deadline:
            raise RuntimeError("el cliente no publico su pista")
        await asyncio.sleep(0.1)
    return room, voice


def post_call_agent() -> SimpleNamespace:
    """Lo unico que `workflows.arm` lee del agente: un post-call `handoff_accepted`."""
    return SimpleNamespace(workflows=AgentWorkflows(post_call=PostCallWorkflow(tool="cobro", when="handoff_accepted")))


async def case(lk, trunk_id, sessions, client_id, areas, area: str, conv: str, *, probe: dict | None = None,
               with_post_call: bool = False, passenger: str = CUSTOMER_PHONE, **transfer_kw):
    """probe: si viene, se llena con lo que paso en la linea (musica, whispers), los eventos con sus datos y el
    estado del post-call de la conversacion. Devuelve, ademas, las teclas que vio la room de cada participante."""
    room, voice = await call_with_customer(lk, trunk_id, f"e2e-transfer-{conv}", passenger)
    dtmf: list[tuple[str, str]] = []

    def on_dtmf(ev) -> None:
        if ev.participant is not None:
            dtmf.append((ev.participant.identity, ev.digit))
    room.on("sip_dtmf_received", on_dtmf)
    session = FakeSession(voice)
    line = transfer.RoomLine(SimpleNamespace(room=room, api=lk), session, customer="cliente", trunk_id=trunk_id,
                             caller_id=smoke.FROM_NUMBER, hold_music=SimpleNamespace(track="default", volume=0.3),
                             max_call_seconds=120)
    holds: list[bool] = []
    whispers: list[tuple[str, str]] = []
    real_hold, real_whisper = line.hold, line.whisper

    async def hold(on):
        holds.append(on)
        await real_hold(on)

    async def whisper(identity, text):
        whispers.append((identity, text))
        await real_whisper(identity, text)
    line.hold, line.whisper = hold, whisper
    if with_post_call:
        with sessions() as s:
            s.add(ConversationRow(id=conv, client_id=client_id, status="active", fields={}, messages=[]))
            s.commit()
        transfer_kw["on_connected"] = lambda member: workflows.arm(sessions, conv, CallMode.entrante,
                                                                   post_call_agent())
    said: list[tuple] = []
    tr = transfer.Transfer(sessions=sessions, line=line, conversation_id=conv, client_id=client_id,
                           areas=list(areas.values()), customer="cliente", caller=CUSTOMER_PHONE,
                           confirm_seconds=4, on_message=lambda role, text, **k: said.append((role, text)),
                           **transfer_kw)
    t = time.monotonic()
    try:
        await line.start()
        outcome = await tr.run(area)
        await asyncio.sleep(1)
        live = {p.identity for p in (await lk.room.list_participants(
            api.ListParticipantsRequest(room=room.name))).participants}
        with sessions() as s:
            leg_rows = list(s.scalars(select(HandoffLeg).where(HandoffLeg.conversation_id == conv)
                                      .order_by(HandoffLeg.created_at)))
            legs = [(leg.result, leg.sip_status, leg.billed_seconds > 0) for leg in leg_rows]
            rows = list(s.scalars(select(Event).where(Event.conversation_id == conv).order_by(Event.id)))
            types = [e.type for e in rows]
            if probe is not None:
                post = s.get(ConversationRow, conv)
                probe.update(holds=holds, whispers=whispers, events=[(e.type, e.data) for e in rows],
                             post_call=post.post_call_status if post else None, dtmf=dtmf,
                             # El destino de cada tramo: "tel..." es un telefono IP del equipo.
                             leg_phones=[leg.phone for leg in leg_rows],
                             leg_ip_phones=[leg.ip_phone for leg in leg_rows],
                             # Cuanto duro cada tramo: la central que lee el interno corta despues de las teclas.
                             leg_seconds=[round((leg.ended_at - leg.answered_at).total_seconds(), 1)
                                          for leg in leg_rows
                                          if leg.ended_at is not None and leg.answered_at is not None])
        return outcome, legs, types, live, session.said, round(time.monotonic() - t, 1)
    finally:
        await line.aclose()
        await room.disconnect()
        with contextlib.suppress(api.TwirpError):   # ya no estaba
            await lk.room.delete_room(api.DeleteRoomRequest(room=room.name))


async def main() -> int:
    lk = api.LiveKitAPI(smoke.URL.replace("ws", "http", 1), smoke.KEY, smoke.SECRET)
    await smoke.wait_ready(lk)
    trunk_id = await smoke.trunk(lk)
    await asyncio.sleep(3)
    sessions, client_id, areas = setup_db()

    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Ventas", "c1")
    ok = (outcome.status, outcome.ended) == ("connected", "returned_to_ai") and \
        [r[:2] for r in legs] == [("busy", 486), ("connected", None)] and legs[1][2] and \
        "cliente" in live and not any(x.startswith(transfer.PERSON_PREFIX) for x in live) and \
        said[-1] == "¿Te puedo ayudar con algo más?" and "handoff.returned_to_ai" in types
    smoke.check("derivacion: ocupado, atiende, 1 y 2", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs}; en la room {sorted(live)}; dijo {said}")

    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Posventa", "c2")
    ok = outcome.status == "failed" and [r[0] for r in legs] == ["no_answer", "not_confirmed", "not_confirmed"] \
        and not legs[0][2] and all(r[2] for r in legs[1:]) and "cliente" in live \
        and said[-1].startswith("No pude comunicarte")      # se cobra desde que atiende, acepte o no
    smoke.check("derivacion: no atiende, corta, no marca", ok,
                f"{outcome.status}/{outcome.result} en {secs} s; tramos {legs}; en la room {sorted(live)}")

    async def resumen():
        return "el titular no responde"

    # 3. Cadena con conexion: Guardia no atiende y pasa a Central (ocupado, atiende, marca 1 y 2).
    probe: dict = {}
    outcome, legs, types, live, said, secs = await case(
        lk, trunk_id, sessions, client_id, areas, "Guardia", "c3", probe=probe, with_post_call=True,
        summary=resumen, get_vars=lambda: {"nota_operador": "Ficha 42, al dia", "cliente": "no gana"})
    reroutes = [d for t, d in probe["events"] if t == "handoff.rerouted"]
    whispers = probe["whispers"]
    ok = (outcome.status, outcome.ended) == ("connected", "returned_to_ai") and \
        [r[:2] for r in legs] == [("no_answer", None), ("busy", 486), ("connected", None)] and \
        probe["holds"] == [True, False] and "handoff.unavailable" not in types and \
        len(reroutes) == 1 and reroutes[0].get("to") == "Central" and reroutes[0].get("reason") == "no_answer" and \
        not any(x.startswith("No pude comunicarte") for x in said) and said[-1] == "¿Te puedo ayudar con algo más?" and \
        len(whispers) == 1 and whispers[0][0].startswith(transfer.PERSON_PREFIX) and \
        "Ficha 42, al dia" in whispers[0][1] and "Central" in whispers[0][1] and \
        not any("Ficha 42" in x for x in said) and "cliente" in live and probe["post_call"] == "armed"
    smoke.check("cadena: sin respuesta, pasa a otra area, conecta y arma el post-call", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs}; musica {probe['holds']}; "
                f"pases {reroutes}; whispers {whispers}; post-call {probe['post_call']}; dijo {said}")

    # 4. Cadena sin conexion: Guardia 2 no atiende, Silencio atiende y no marca 1.
    probe = {}
    outcome, legs, types, live, said, secs = await case(
        lk, trunk_id, sessions, client_id, areas, "Guardia 2", "c4", probe=probe, with_post_call=True,
        summary=resumen, get_vars=lambda: {"nota_operador": "x"})
    ok = outcome.status == "failed" and [r[0] for r in legs] == ["no_answer", "not_confirmed"] and \
        probe["holds"] == [True, False] and probe["post_call"] is None and \
        sum(1 for t, _ in probe["events"] if t == "handoff.rerouted") == 1 and \
        "cliente" in live and len(said) == 2 and said[0].startswith("Te paso con Guardia 2") and \
        said[1].startswith("No pude comunicarte")
    smoke.check("cadena: termina sin conectar, no arma el post-call", ok,
                f"{outcome.status}/{outcome.result} en {secs} s; tramos {legs}; musica {probe['holds']}; "
                f"post-call {probe['post_call']}; dijo {said}")

    # 5. Rutas en ciclo: A -> B -> A corta al volver a A.
    probe = {}
    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Ciclo A", "c5",
                                                        probe=probe)
    ok = outcome.status == "failed" and len(legs) == 2 and probe["holds"] == [True, False] and \
        sum(1 for t, _ in probe["events"] if t == "handoff.rerouted") == 1 and "cliente" in live
    smoke.check("cadena: el ciclo se corta", ok, f"{outcome.status} en {secs} s; tramos {legs}; dijo {said}")

    # 6. Progreso: cada cambio de fase sale en un snapshot; sonando antes de atender, con la persona real.
    snaps: list[dict] = []
    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Timbre", "c6",
                                                        on_progress=snaps.append)
    final = snaps[-1] if snaps else {}
    steps = [(s["phase"], len(s["legs"])) for s in snaps if s["phase"]]
    first, second = (final.get("legs") or [{}, {}])[:2]
    names = lambda leg: [p for p, _ in leg.get("phases", [])]
    ringing = dict(second.get("phases", [])).get("ringing", 0)
    payload = json.dumps(snaps)
    ok = outcome.status == "connected" and final.get("state") == "connected" and \
        [s["state"] for s in snaps[:-1]] == ["running"] * (len(snaps) - 1) and \
        names(first) == ["dialing", "ringing"] and first.get("result") == "no_answer" and \
        names(second)[:3] == ["dialing", "ringing", "summary"] and "whisper" in names(second) and \
        second.get("result") == "confirmed" and ringing >= 2 and \
        steps.index(("ringing", 2)) < steps.index(("summary", 2)) and \
        "+549351" not in payload and "3510000" not in payload
    smoke.check("progreso: sonando antes de atender y final conectada", ok,
                f"{outcome.status} en {secs} s; fases {steps}; final {final}")

    # 7. La persona de "Si nadie atiende": despues de los dos miembros, en lugar de pasar a otra area.
    snaps = []
    probe: dict = {}
    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Respaldo", "c7",
                                                        probe=probe, on_progress=snaps.append)
    final = snaps[-1] if snaps else {}
    marks = [(leg["n"], leg["of"], leg["person"], leg["no_answer"], leg["result"]) for leg in final.get("legs", [])]
    dialing = [d.get("no_answer") for t, d in probe["events"] if t == "handoff.dialing"]
    ok = (outcome.status, outcome.ended) == ("connected", "returned_to_ai") and \
        [r[0] for r in legs] == ["no_answer", "no_answer", "connected"] and legs[2][2] and \
        marks == [(1, 3, "Respaldo 1", False, "no_answer"), (2, 3, "Respaldo 2", False, "no_answer"),
                  (3, 3, "Respaldo guardia", True, "confirmed")] and dialing == [None, None, True] and \
        "handoff.rerouted" not in types and probe["holds"] == [True, False] and "cliente" in live and \
        said[-1] == "¿Te puedo ayudar con algo más?"
    smoke.check("si nadie atiende: la persona marca 1", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs}; intentos {marks}; dijo {said}")

    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Respaldo corta",
                                                        "c8")
    ok = outcome.status == "failed" and [r[0] for r in legs] == ["no_answer", "no_answer", "not_confirmed"] and \
        "cliente" in live and not any(x.startswith(transfer.PERSON_PREFIX) for x in live) and \
        said[-1].startswith("No pude comunicarte")
    smoke.check("si nadie atiende: la persona corta y vuelve el agente", ok,
                f"{outcome.status}/{outcome.result} en {secs} s; tramos {legs}; en la room {sorted(live)}; dijo {said}")

    # 8. Area con "Conectar al atender" (una centralita): conecta apenas atiende, sin whisper ni 1; el pasajero marca
    #    1 y 2 y la central los lee (lo deja ver con la tecla 5) sin devolverlos. Con return_digits="#9" el 2 del
    #    pasajero no vuelve a la IA y la llamada sigue conectada hasta que corta la central.
    probe = {}
    outcome, legs, types, live, said, secs = await case(
        lk, trunk_id, sessions, client_id, areas, "Centralita", "c9", probe=probe, passenger=PASSENGER_DTMF)
    confirmed = next((d for t, d in probe["events"] if t == "handoff.confirmed"), {})
    from_customer = [d for who, d in probe["dtmf"] if who == "cliente"]
    from_person = [d for who, d in probe["dtmf"] if who.startswith(transfer.PERSON_PREFIX)]
    ok = (outcome.status, outcome.ended) == ("connected", "person_hung_up") and \
        [r[:2] for r in legs] == [("connected", None)] and legs[0][2] and \
        not probe["whispers"] and confirmed.get("auto") is True and \
        from_customer == ["1", "2"] and from_person == ["5"] and \
        probe["leg_seconds"] and probe["leg_seconds"][0] >= 10 and \
        "handoff.returned_to_ai" not in types and "cliente" in live and \
        said[-1] == "¿Te puedo ayudar con algo más?"
    smoke.check("area con centralita: conecta al atender, el pasajero marca 1 y 2 y la central los recibe", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs} ({probe['leg_seconds']} s); "
                f"whispers {probe['whispers']}; confirmado {confirmed}; teclas del pasajero {from_customer}, "
                f"de la central {from_person}; dijo {said}")

    # 9. Early media (183 con audio, sin contestar nunca): livekit-sip da por atendido el tramo y, con "Conectar al
    #    atender", el pasajero queda conectado con el IVR central; no cae en el respaldo.
    probe = {}
    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Early media",
                                                        "c10", probe=probe)
    confirmed = next((d for t, d in probe["events"] if t == "handoff.confirmed"), {})
    ok = outcome.status == "connected" and [r[0] for r in legs] == ["connected"] and legs[0][2] and \
        not probe["whispers"] and confirmed.get("auto") is True and \
        "handoff.answered" in types and "handoff.rerouted" not in types and "cliente" in live
    smoke.check("early media: livekit-sip lo da por atendido y conecta sin respaldo", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs}; confirmado {confirmed}; "
                f"whispers {probe['whispers']}; dijo {said}")

    # 10. Derivacion a un telefono IP del equipo registrado en nuestro Asterisk (sin canal de Anura): el telefono
    #     falso atiende, marca 1 y 2 (vuelta a la IA) y el tramo queda como ip_phone.
    probe = {}
    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas, "Telefono IP", "c11",
                                                        probe=probe)
    from_person = [d for who, d in probe["dtmf"] if who.startswith(transfer.PERSON_PREFIX)]
    ok = (outcome.status, outcome.ended) == ("connected", "returned_to_ai") and \
        [r[:2] for r in legs] == [("connected", None)] and legs[0][2] and \
        probe["leg_phones"] == ["tel000000000001"] and probe["leg_ip_phones"] == [True] and \
        from_person[:2] == ["1", "2"] and probe["whispers"] and "cliente" in live and \
        said[-1] == "¿Te puedo ayudar con algo más?"
    smoke.check("telefono IP: suena en el telefono del equipo y marca 1 y 2", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs} ({probe['leg_phones']}, "
                f"ip {probe['leg_ip_phones']}); teclas del telefono {from_person}; whispers {probe['whispers']}; "
                f"dijo {said}")

    # 11. El otro telefono IP esta en el archivo de cuentas pero no registra: Asterisk lo reporta offline y la
    #     derivacion lo saltea sin marcarlo; el area pasa a la siguiente (no_members) sin "No pude comunicarte" y
    #     atiende un celular.
    probe = {}
    outcome, legs, types, live, said, secs = await case(lk, trunk_id, sessions, client_id, areas,
                                                        "Telefono IP apagado", "c12", probe=probe)
    reroutes = [d for t, d in probe["events"] if t == "handoff.rerouted"]
    ok = outcome.status == "connected" and [r[0] for r in legs] == ["connected"] and legs[0][2] and \
        probe["leg_phones"] == ["+5493510000001"] and probe["leg_ip_phones"] == [False] and \
        [(r.get("to"), r.get("reason")) for r in reroutes] == [("Respaldo telefono", "no_members")] and \
        not any(x.startswith("No pude comunicarte") for x in said) and "cliente" in live
    smoke.check("telefono IP offline: se saltea y el area pasa a la siguiente", ok,
                f"{outcome.status}/{outcome.ended} en {secs} s; tramos {legs} ({probe['leg_phones']}, "
                f"ip {probe['leg_ip_phones']}); pases {reroutes}; dijo {said}")
    await lk.aclose()

    failed = [n for n, ok, _ in smoke.RESULTS if not ok]
    print(f"\n{len(smoke.RESULTS) - len(failed)}/{len(smoke.RESULTS)} casos OK"
          + (f"; fallaron: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    code = asyncio.run(main())
    sys.stdout.flush()
    # Sin el cierre normal: al recolectar los handles el SDK de LiveKit imprime AssertionError de mas.
    os._exit(code)
