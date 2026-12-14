"""Llamadas directas de punta a punta contra el Anura falso (`make e2e-sip`, docs/features/EQUIPO_TELEFONIA.md).

Corre el codigo real de app/voice/direct.py (Outbound/OutboundRoom y TeamCall/TeamRoom, con Transfer y RoomLine de
la derivacion) sobre el LiveKit, livekit-sip y nuestro Asterisk aislados, con una base SQLite propia. Sin
inferencia: el TTS es un tono, el VAD es por energia y el STT devuelve "(voz)" por frase (alcanza para ver los
mensajes con su WAV). Casos:

1. Saliente: el usuario del panel ("user-u1") entra y publica un tono; el worker marca al Anura falso (un eco),
   el contacto atiende, el usuario escucha su tono de vuelta (audio en los dos sentidos), hay mensajes de los dos
   lados con su WAV, las teclas del usuario (publish_dtmf, como el teclado del panel) quedan como "Marcó 12" (y las
   que devuelve el eco, como del contacto) y, al salir el usuario, la llamada queda finalizada.
2. Entrante al equipo por celular: con un "cliente" ya en la room, suenan las personas del numero en orden (la
   primera da ocupado, la segunda atiende y marca 1), quedan conectadas y termina cuando corta la persona.
3. Entrante al equipo, conectar al atender: una central que atiende y no marca nada queda conectada sin whisper; el
   pasajero marca 1 (el IVR de la central) y la central lo recibe (lo devuelve por DTMF), el 1 queda en la
   conversacion ("Marcó 1" con el tramo, evento call.dtmf) y termina cuando corta.
4. Entrante al equipo, "si nadie atiende" una persona (team_fallback member): la unica del numero no atiende, se
   llama a la persona de respaldo, que marca 1, y termina cuando corta.
5. Entrante al equipo con reintentos (team_retry_*): la unica del numero da ocupado; aviso de ocupado, musica y se
   la vuelve a llamar cada 2 s hasta el tope (8 s); despues el respaldo "corta" con su mensaje.
6. Entrante al equipo a un telefono IP (el telefono falso de T1, registrado en nuestro Asterisk): suena, atiende y
   marca 1, conecta y corta la persona, sin pasar por Anura. Con el telefono apagado (status offline), se saltea sin
   marcarlo y el respaldo corta con su mensaje.
"""
import asyncio
import contextlib
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from livekit.agents import vad as agents_vad
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, "/e2e")
import smoke

from app.config import settings
from app.conversation.models import ConversationState
from app.conversation.store import ConversationStore
from app.db import Base
from app.models import (
    CallMode,
    CallRow,
    CallStatus,
    Client,
    Event,
    HandoffLeg,
    PhoneNumber,
    TeamMember,
    Tier,
    User,
)
from app.services.calls import TeamPerson, TeamRoute
from app.voice import direct
from app.voice import handoff as transfer
from livekit import api, rtc

TTS_RATE = 24000
ECHO = "+5493510000008"           # atiende y devuelve lo que escucha
CUSTOMER_PHONE = "+5493519999999"  # cualquier otro numero: atiende y habla
DTMF_CUSTOMER = "+5493519000001"   # atiende, marca 1 y habla
CENTRAL = "+5493510000009"         # atiende sola, lee un digito y lo devuelve
TEL_REG = "tel000000000001"        # el telefono IP falso (tests/e2e_sip/fake-telefono, phones.sh)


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


class EnergyVadStream:
    """Fin de habla tras 0,4 s de silencio o 1,5 s de voz seguida (el silero real necesita voz, no un tono)."""

    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue()
        self.frames: list = []
        self.voiced = self.silence = 0.0

    def push_frame(self, frame):
        seconds = frame.samples_per_channel / frame.sample_rate
        rms = float(np.sqrt(np.mean(np.frombuffer(bytes(frame.data), np.int16).astype(np.float32) ** 2)))
        if rms > 300:
            self.frames.append(frame)
            self.voiced += seconds
            self.silence = 0.0
        elif self.frames:
            self.frames.append(frame)
            self.silence += seconds
        if self.frames and (self.silence >= 0.4 or self.voiced >= 1.5):
            self.queue.put_nowait(SimpleNamespace(type=agents_vad.VADEventType.END_OF_SPEECH, frames=self.frames))
            self.frames, self.voiced, self.silence = [], 0.0, 0.0

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()


async def recognize(frames, language=None):
    return SimpleNamespace(alternatives=[SimpleNamespace(text="(voz)")])


def fake_voice() -> direct.Voice:
    return direct.Voice(SimpleNamespace(stream=EnergyVadStream), SimpleNamespace(recognize=recognize),
                        SimpleNamespace(sample_rate=TTS_RATE, synthesize=lambda text: ToneStream(1.0)))


def setup_db():
    engine = create_engine("sqlite:////tmp/e2e-direct.db")
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)
    with sessions() as s:
        tier = Tier(name="e2e", unified_minutes=False, direct_calls=True)
        s.add(tier)
        s.flush()
        client = Client(name="E2E", slug="e2e", tier_id=tier.id)
        s.add(client)
        s.flush()
        user = User(email="ana@e2e.com", password_hash="x", role="client", client_id=client.id, name="Ana")
        number = PhoneNumber(e164=smoke.FROM_NUMBER, client_id=client.id)
        s.add_all([user, number])
        s.flush()
        members = []
        for name, phone in (("Ocupado", "+5493510000002"), ("Pedro", "+5493510000001"),
                            ("Nadie", "+5493510000003")):
            m = TeamMember(client_id=client.id, name=name, phone=phone)
            s.add(m)
            s.flush()
            members.append(TeamPerson(member_id=m.id, name=name, phone=phone, user_id=None))
        # La persona del teléfono IP: su destino es su usuario SIP (el teléfono falso de T1), sin celular.
        fanvil = TeamMember(client_id=client.id, name="Fanvil", ip_phone_user=TEL_REG)
        s.add(fanvil)
        s.flush()
        members.append(TeamPerson(member_id=fanvil.id, name="Fanvil", phone=None, user_id=None,
                                  ip_phone_user=TEL_REG))
        s.commit()
        return sessions, client.id, user.id, number.id, members


def ip_status(user: str, status: str) -> None:
    """El archivo que escribe el bucle de Asterisk (app/services/ip_phones.py): `<user> online|offline`."""
    path = settings.call_recordings_dir / "line-spool" / "phones" / "status"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{user} {status}\n")


def new_call(sessions, client_id: str, conv: str, mode: str, phone: str, number_id: str, user_id=None) -> None:
    with sessions() as s:
        ConversationStore.add(s, ConversationState(conversation_id=conv, agent_id="", client_id=client_id,
                                                   fields={}))
        s.flush()
        s.add(CallRow(conversation_id=conv, client_id=client_id, mode=mode, phone=phone, phone_number_id=number_id,
                      user_id=user_id, status=CallStatus.en_curso if mode == CallMode.entrante else CallStatus.sonando))
        s.commit()


async def join(name: str, identity: str) -> rtc.Room:
    room = rtc.Room()
    token = (api.AccessToken(smoke.KEY, smoke.SECRET).with_identity(identity)
             .with_grants(api.VideoGrants(room_join=True, room=name, can_publish_data=True)).to_jwt())
    await room.connect(smoke.URL, token)
    return room


def peaks(room: rtc.Room, out: dict) -> None:
    def on_track(track, pub, p):
        async def read():
            async for e in rtc.AudioStream(track, sample_rate=16000, num_channels=1):
                data = np.frombuffer(bytes(e.frame.data), np.int16)
                out[p.identity] = max(out.get(p.identity, 0), int(np.abs(data).max(initial=0)))
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            asyncio.create_task(read())
    room.on("track_subscribed", on_track)


async def outbound(lk, trunk_id, sessions, client_id, user_id, number_id) -> None:
    conv, name = "d1", "e2e-direct-out"
    new_call(sessions, client_id, conv, CallMode.directa, ECHO, number_id, user_id)
    store = ConversationStore(sessions)
    worker = await join(name, "agente")
    user = await join(name, f"user-{user_id}")
    heard: dict = {}
    peaks(user, heard)
    states: list[str] = []
    user.on("data_received", lambda d: states.append(json.loads(d.data)["state"]) if d.topic == "call_status" else None)
    mic = transfer.Speaker("mic", 48000)
    await mic.publish(user)
    await mic.play(tone(1.0, 48000, 330) + b"\x00\x00" * 24000, loop=True)   # 1 s de tono, 0,5 s de silencio
    line = direct.OutboundRoom(SimpleNamespace(room=worker, api=lk), fake_voice(), trunk_id=trunk_id,
                               voice_name="e2e")
    metadata = {"conversation_id": conv, "direct": True, "phone": ECHO, "from_number": smoke.FROM_NUMBER,
                "user_identity": f"user-{user_id}", "user_name": "Ana", "max_duration_seconds": 60,
                "join_timeout_seconds": 10, "recording_notice": True, "voice": "e2e"}
    out = direct.Outbound(sessions=sessions, store=store, line=line, metadata=metadata)
    t = time.monotonic()
    try:
        await line.start()
        task = asyncio.create_task(out.run())
        deadline = time.monotonic() + 20
        while "active" not in states and time.monotonic() < deadline and not task.done():
            await asyncio.sleep(0.2)
        await asyncio.sleep(2)           # el aviso de grabacion (1 s de tono) a los dos
        heard.clear()                    # desde aca, lo que vuelve del contacto es el tono del usuario (eco)
        for code, digit in ((1, "1"), (2, "2")):     # el teclado del panel (publishDtmf)
            await user.local_participant.publish_dtmf(code=code, digit=digit)
        await asyncio.sleep(4)
        await mic.stop()
        await user.disconnect()          # corta el usuario
        result = await asyncio.wait_for(task, 15)
        await asyncio.sleep(0.5)
        with sessions() as s:
            call = s.get(CallRow, conv)
            status, reason, started = call.status, call.ended_reason, call.started_at
        msgs = store.get(conv).messages
        roles = sorted({(m.role, m.person) for m in msgs if m.recording}, key=str)
        keys = [(m.role, m.person, m.text) for m in msgs if m.dtmf]
        # El eco del Anura falso devuelve tambien los digitos: el contacto "marca" 1 y 2 (entre frases del eco).
        echoed = "".join(m.dtmf for m in msgs if m.dtmf and m.role == "user")
        live = {p.identity for p in (await lk.room.list_participants(
            api.ListParticipantsRequest(room=name))).participants}
        ok = result == "completed" and status == CallStatus.finalizada and reason == "person_hangup" and started \
            and roles == [("assistant", "Ana"), ("user", None)] and heard.get("contact", 0) > 500 \
            and states[:2] == ["joining", "dialing"] and "active" in states \
            and keys[0] == ("assistant", "Ana", "Marcó 12") and echoed == "12"
        smoke.check("directa saliente: atiende, audio de ida y vuelta, teclas del panel, corta el usuario", ok,
                    f"{result}/{status}/{reason} en {time.monotonic() - t:.1f} s; estados {states}; teclas {keys}; "
                    f"mensajes con WAV {roles} ({len(msgs)}); audio del contacto {heard.get('contact', 0)}; "
                    f"en la room {sorted(live)}")
    finally:
        await line.aclose()
        await worker.disconnect()
        with contextlib.suppress(api.TwirpError):
            await lk.room.delete_room(api.DeleteRoomRequest(room=name))


async def inbound_by_phone(lk, trunk_id, sessions, client_id, number_id, members, backup=None) -> None:
    """Caso 2 (members: ocupado y Pedro) o, con backup, el 4: la persona del numero no atiende y atiende backup."""
    conv, name = ("d4", "e2e-direct-backup") if backup else ("d2", "e2e-direct-team")
    new_call(sessions, client_id, conv, CallMode.entrante, CUSTOMER_PHONE, number_id)
    store = ConversationStore(sessions)
    worker = await join(name, "agente")
    result, status, _ = await smoke.dial(lk, trunk_id, name, CUSTOMER_PHONE, "cliente", ring=8)
    assert result == "answered", (result, status)
    deadline = time.monotonic() + 5
    while not any(p.identity == "cliente" and p.track_publications for p in worker.remote_participants.values()):
        if time.monotonic() > deadline:
            raise RuntimeError("el cliente no publico su pista")
        await asyncio.sleep(0.1)
    line = direct.TeamRoom(SimpleNamespace(room=worker, api=lk), fake_voice(), customer="cliente", trunk_id=trunk_id,
                           caller_id=smoke.FROM_NUMBER, voice_name="e2e")
    route = TeamRoute(members=members, ring_first="phone", ring_seconds=6, schedule=None,
                      fallback="member" if backup else "hangup", fallback_member=backup,
                      fallback_message="", agent_id=None, number_e164=smoke.FROM_NUMBER, number_label="Ventas")
    team = direct.TeamCall(sessions=sessions, store=store, line=line, conversation_id=conv, client_id=client_id,
                           route=route, customer="cliente", caller=CUSTOMER_PHONE, confirm_seconds=4)
    t = time.monotonic()
    try:
        await line.start()
        outcome = await asyncio.wait_for(team.run(), 60)
        await asyncio.sleep(1)
        with sessions() as s:
            legs = [(leg.result, leg.sip_status, leg.billed_seconds > 0)
                    for leg in s.scalars(select(HandoffLeg).where(HandoffLeg.conversation_id == conv)
                                         .order_by(HandoffLeg.created_at))]
        msgs = store.get(conv).messages
        persons = {(m.role, m.person) for m in msgs if m.recording}
        live = {p.identity for p in (await lk.room.list_participants(
            api.ListParticipantsRequest(room=name))).participants}
        first = ("no_answer", None) if backup else ("busy", 486)
        ok = outcome == "answered" and team.reason == "person_hangup" and \
            [r[:2] for r in legs] == [first, ("connected", None)] and legs[1][2] and \
            ("assistant", "Pedro") in persons and "cliente" in live and \
            not any(x.startswith(transfer.PERSON_PREFIX) for x in live)
        smoke.check("directa entrante al equipo: nadie atiende, la persona de respaldo marca 1" if backup else
                    "directa entrante al equipo: ocupado, atiende y marca 1, corta la persona", ok,
                    f"{outcome}/{team.reason} en {time.monotonic() - t:.1f} s; tramos {legs}; "
                    f"mensajes con WAV {sorted(persons, key=str)}; en la room {sorted(live)}")
    finally:
        await line.aclose()
        await worker.disconnect()
        with contextlib.suppress(api.TwirpError):
            await lk.room.delete_room(api.DeleteRoomRequest(room=name))


async def connect_on_answer(lk, trunk_id, sessions, client_id, number_id) -> None:
    conv, name = "d3", "e2e-direct-central"
    new_call(sessions, client_id, conv, CallMode.entrante, DTMF_CUSTOMER, number_id)
    with sessions() as s:
        central = TeamMember(client_id=client_id, name="Central", phone=CENTRAL)
        s.add(central)
        s.commit()
        members = [TeamPerson(member_id=central.id, name="Central", phone=CENTRAL, user_id=None)]
    store = ConversationStore(sessions)
    worker = await join(name, "agente")
    dtmf: list[tuple[str, str]] = []
    worker.on("sip_dtmf_received", lambda e: dtmf.append((e.participant.identity, e.digit)))
    result, status, _ = await smoke.dial(lk, trunk_id, name, DTMF_CUSTOMER, "cliente", ring=8)
    assert result == "answered", (result, status)
    deadline = time.monotonic() + 5
    while not any(p.identity == "cliente" and p.track_publications for p in worker.remote_participants.values()):
        if time.monotonic() > deadline:
            raise RuntimeError("el cliente no publico su pista")
        await asyncio.sleep(0.1)
    line = direct.TeamRoom(SimpleNamespace(room=worker, api=lk), fake_voice(), customer="cliente", trunk_id=trunk_id,
                           caller_id=smoke.FROM_NUMBER, voice_name="e2e")
    whispers: list[str] = []
    real_whisper = line.whisper

    async def whisper(identity, text):
        whispers.append(text)
        await real_whisper(identity, text)
    line.whisper = whisper
    route = TeamRoute(members=members, ring_first="phone", ring_seconds=6, schedule=None, fallback="hangup",
                      fallback_message="", agent_id=None, number_e164=smoke.FROM_NUMBER, number_label="Remises",
                      connect_on_answer=True)
    team = direct.TeamCall(sessions=sessions, store=store, line=line, conversation_id=conv, client_id=client_id,
                           route=route, customer="cliente", caller=DTMF_CUSTOMER, confirm_seconds=4)
    t = time.monotonic()
    try:
        await line.start()
        outcome = await asyncio.wait_for(team.run(), 60)
        await asyncio.sleep(1)
        with sessions() as s:
            legs = [(leg.result, leg.answered_at is not None, leg.billed_seconds > 0)
                    for leg in s.scalars(select(HandoffLeg).where(HandoffLeg.conversation_id == conv))]
        msgs = store.get(conv).messages
        persons = {(m.role, m.person) for m in msgs if m.recording}
        from_central = [d for who, d in dtmf if who.startswith(transfer.PERSON_PREFIX)]
        keys = [(m.role, m.text, bool(m.handoff_leg)) for m in msgs if m.dtmf]
        with sessions() as s:
            key_events = [e.data["digit"] for e in s.scalars(select(Event).where(Event.conversation_id == conv,
                                                                                 Event.type == "call.dtmf"))]
        ok = outcome == "answered" and team.reason == "person_hangup" and legs == [("connected", True, True)] and \
            not whispers and ("assistant", "Central") in persons and ("cliente", "1") in dtmf and \
            from_central == ["1"] and keys == [("user", "Marcó 1", True)] and key_events == ["1"]
        smoke.check("directa entrante, conectar al atender: sin whisper, el 1 del pasajero llega a la central y queda "
                    "en la conversacion", ok,
                    f"{outcome}/{team.reason} en {time.monotonic() - t:.1f} s; tramos {legs}; whisper {whispers}; "
                    f"DTMF {dtmf}; teclas {keys} {key_events}; mensajes con WAV {sorted(persons, key=str)}")
    finally:
        await line.aclose()
        await worker.disconnect()
        with contextlib.suppress(api.TwirpError):
            await lk.room.delete_room(api.DeleteRoomRequest(room=name))


async def retries(lk, trunk_id, sessions, client_id, number_id, members) -> None:
    conv, name = "d5", "e2e-direct-retry"
    new_call(sessions, client_id, conv, CallMode.entrante, CUSTOMER_PHONE, number_id)
    store = ConversationStore(sessions)
    worker = await join(name, "agente")
    result, status, _ = await smoke.dial(lk, trunk_id, name, CUSTOMER_PHONE, "cliente", ring=8)
    assert result == "answered", (result, status)
    deadline = time.monotonic() + 5
    while not any(p.identity == "cliente" and p.track_publications for p in worker.remote_participants.values()):
        if time.monotonic() > deadline:
            raise RuntimeError("el cliente no publico su pista")
        await asyncio.sleep(0.1)
    line = direct.TeamRoom(SimpleNamespace(room=worker, api=lk), fake_voice(), customer="cliente", trunk_id=trunk_id,
                           caller_id=smoke.FROM_NUMBER, voice_name="e2e")
    said: list[str] = []
    real_say = line.say

    async def say(text, *a, **kw):
        said.append(text)
        await real_say(text, *a, **kw)
    line.say = say
    route = TeamRoute(members=members, ring_first="phone", ring_seconds=6, schedule=None, fallback="hangup",
                      fallback_message="No lo hemos podido conectar.", agent_id=None,
                      number_e164=smoke.FROM_NUMBER, number_label="Remises",
                      retry_seconds=8, retry_interval_seconds=2, retry_message="Aguarde en línea, por favor.")
    team = direct.TeamCall(sessions=sessions, store=store, line=line, conversation_id=conv, client_id=client_id,
                           route=route, customer="cliente", caller=CUSTOMER_PHONE, confirm_seconds=4)
    t = time.monotonic()
    try:
        await line.start()
        outcome = await asyncio.wait_for(team.run(), 60)
        await asyncio.sleep(1)
        with sessions() as s:
            legs = [(leg.result, leg.sip_status)
                    for leg in s.scalars(select(HandoffLeg).where(HandoffLeg.conversation_id == conv)
                                         .order_by(HandoffLeg.created_at))]
            events = [(e.type, e.data) for e in s.scalars(select(Event).where(
                Event.conversation_id == conv, Event.type.in_(("team.retry", "team.fallback"))).order_by(Event.id))]
        live = {p.identity for p in (await lk.room.list_participants(
            api.ListParticipantsRequest(room=name))).participants}
        # Quien llama oye el aviso de ocupado (una vez) y despues el de los reintentos: el codigo los dice asi
        # desde los avisos apenas falla una persona (team_busy_message), y los reintentos no lo repiten.
        ok = outcome == "hangup" and team.reason == "team_no_answer" and len(legs) >= 3 and \
            all(leg == ("busy", 486) for leg in legs) and team.retries == len(legs) - 1 and \
            said == [direct.BUSY_MESSAGE, "Aguarde en línea, por favor.", "No lo hemos podido conectar."] and \
            events == [("team.retry", {"seconds": 8}), ("team.fallback", {"fallback": "hangup",
                                                                         "reason": "team_no_answer",
                                                                         "retries": team.retries})] and \
            not any(x.startswith(transfer.PERSON_PREFIX) for x in live)
        smoke.check("directa entrante al equipo con reintentos: ocupado, aviso, reintentos y el respaldo", ok,
                    f"{outcome}/{team.reason} en {time.monotonic() - t:.1f} s; tramos {legs}; "
                    f"reintentos {team.retries}; dijo {said}; eventos {events}; en la room {sorted(live)}")
    finally:
        await line.aclose()
        await worker.disconnect()
        with contextlib.suppress(api.TwirpError):
            await lk.room.delete_room(api.DeleteRoomRequest(room=name))


async def inbound_by_ip_phone(lk, trunk_id, sessions, client_id, number_id, person, *, offline: bool) -> None:
    """Caso 6: la unica persona del numero tiene el telefono IP falso de T1. Registrado: suena, atiende, marca 1 y
    conecta (sin canal de Anura). Apagado (status offline): se saltea sin marcarlo y el respaldo corta con su
    mensaje."""
    conv, name = ("d7", "e2e-direct-ip-offline") if offline else ("d6", "e2e-direct-ip-phone")
    ip_status(person.ip_phone_user, "offline" if offline else "online")
    new_call(sessions, client_id, conv, CallMode.entrante, CUSTOMER_PHONE, number_id)
    store = ConversationStore(sessions)
    worker = await join(name, "agente")
    result, status, _ = await smoke.dial(lk, trunk_id, name, CUSTOMER_PHONE, "cliente", ring=8)
    assert result == "answered", (result, status)
    deadline = time.monotonic() + 5
    while not any(p.identity == "cliente" and p.track_publications for p in worker.remote_participants.values()):
        if time.monotonic() > deadline:
            raise RuntimeError("el cliente no publico su pista")
        await asyncio.sleep(0.1)
    line = direct.TeamRoom(SimpleNamespace(room=worker, api=lk), fake_voice(), customer="cliente", trunk_id=trunk_id,
                           caller_id=smoke.FROM_NUMBER, voice_name="e2e")
    fallback_message = "No lo hemos podido conectar."
    route = TeamRoute(members=[person], ring_first="phone", ring_seconds=6, schedule=None, fallback="hangup",
                      fallback_message=fallback_message, agent_id=None, number_e164=smoke.FROM_NUMBER,
                      number_label="Ventas", number_id=number_id)
    team = direct.TeamCall(sessions=sessions, store=store, line=line, conversation_id=conv, client_id=client_id,
                           route=route, customer="cliente", caller=CUSTOMER_PHONE, confirm_seconds=4)
    t = time.monotonic()
    try:
        await line.start()
        outcome = await asyncio.wait_for(team.run(), 60)
        await asyncio.sleep(1)
        with sessions() as s:
            legs = [(leg.result, leg.phone, leg.ip_phone, leg.billed_seconds > 0)
                    for leg in s.scalars(select(HandoffLeg).where(HandoffLeg.conversation_id == conv)
                                         .order_by(HandoffLeg.created_at))]
        msgs = store.get(conv).messages
        persons = {(m.role, m.person) for m in msgs if m.recording}
        if offline:
            ok = outcome == "hangup" and team.reason == "team_no_answer" and legs == [] and \
                [m.text for m in msgs if m.role == "assistant"] == [fallback_message]
            smoke.check("directa entrante al telefono IP apagado: se saltea y el respaldo corta", ok,
                        f"{outcome}/{team.reason} en {time.monotonic() - t:.1f} s; tramos {legs}; "
                        f"mensajes {[m.text for m in msgs]}")
        else:
            ok = outcome == "answered" and team.reason == "person_hangup" and \
                [leg[:3] for leg in legs] == [("connected", person.ip_phone_user, True)] and legs[0][3] and \
                ("assistant", "Fanvil") in persons
            smoke.check("directa entrante al telefono IP: suena, atiende, marca 1 y conecta sin Anura", ok,
                        f"{outcome}/{team.reason} en {time.monotonic() - t:.1f} s; tramos {legs}; "
                        f"mensajes con WAV {sorted(persons, key=str)}")
    finally:
        await line.aclose()
        await worker.disconnect()
        with contextlib.suppress(api.TwirpError):
            await lk.room.delete_room(api.DeleteRoomRequest(room=name))


async def main() -> int:
    # Los WAV, fuera del codigo montado (solo lectura).
    settings.call_recordings_dir = Path("/tmp/e2e-direct/recordings")
    settings.notice_audio_dir = Path("/tmp/e2e-direct/notices")
    # Corta el usuario del panel: sin los 30 s de espera a que vuelva a entrar (recargo la pagina).
    direct.PANEL_REJOIN_GRACE_SECONDS = 1
    lk = api.LiveKitAPI(smoke.URL.replace("ws", "http", 1), smoke.KEY, smoke.SECRET)
    await smoke.wait_ready(lk)
    trunk_id = await smoke.trunk(lk)
    await asyncio.sleep(3)
    sessions, client_id, user_id, number_id, members = setup_db()
    await outbound(lk, trunk_id, sessions, client_id, user_id, number_id)
    await inbound_by_phone(lk, trunk_id, sessions, client_id, number_id, members[:2])
    await connect_on_answer(lk, trunk_id, sessions, client_id, number_id)
    await inbound_by_phone(lk, trunk_id, sessions, client_id, number_id, members[2:3], backup=members[1])
    await retries(lk, trunk_id, sessions, client_id, number_id, members[:1])
    await inbound_by_ip_phone(lk, trunk_id, sessions, client_id, number_id, members[3], offline=False)
    await inbound_by_ip_phone(lk, trunk_id, sessions, client_id, number_id, members[3], offline=True)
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
