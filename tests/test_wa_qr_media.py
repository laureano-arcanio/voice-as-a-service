"""Puente wa-qr-media (app/wa_qr_media): contrato C con un sidecar falso (WebSocket) y un agente falso (rtc).

Los casos de autenticación y de primer frame no necesitan LiveKit y corren en `make test`. Los de audio van contra el
LiveKit de desarrollo (WA_QR_MEDIA_TEST_LIVEKIT_URL/_KEY/_SECRET; `make wa-qr-media-test` los toma de .env.dev) con
rooms `qa-wa-media-*` que se borran al terminar; sin esas variables se saltan.
"""
import array
import asyncio
import json
import math
import os
import time
import uuid
from pathlib import Path

import aiohttp
import pytest
import yaml
from aiohttp import web
from livekit import api, rtc

from app.wa_qr_media import server as bridge_server

TOKEN = "t5-token"
RATE, N = 16000, 960
LK_URL = os.environ.get("WA_QR_MEDIA_TEST_LIVEKIT_URL", "")
LK_KEY = os.environ.get("WA_QR_MEDIA_TEST_LIVEKIT_KEY", "")
LK_SECRET = os.environ.get("WA_QR_MEDIA_TEST_LIVEKIT_SECRET", "")
DUMMY_URL = "ws://127.0.0.1:1"   # LiveKit inexistente: para los casos que no llegan a entrar
needs_livekit = pytest.mark.skipif(not (LK_URL and LK_KEY and LK_SECRET), reason="sin LiveKit de desarrollo")


@pytest.fixture
async def bridge():
    """El puente real en un puerto libre; devuelve la URL base del WebSocket."""
    runner = web.AppRunner(bridge_server.make_app(TOKEN, LK_URL or DUMMY_URL))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    yield f"http://127.0.0.1:{port}"
    await runner.cleanup()


async def _ws(base, token=TOKEN):
    s = aiohttp.ClientSession()
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    ws = await s.ws_connect(f"{base}/calls/conv-1", headers=headers)
    return s, ws


async def _close_code(ws, timeout=5):
    async def _drain():
        async for _ in ws:
            pass
    await asyncio.wait_for(_drain(), timeout)
    return ws.close_code


@pytest.mark.parametrize("token", ["otro", "", None])
async def test_bearer_invalido_cierra_4001(bridge, token):
    s, ws = await _ws(bridge, token)
    try:
        assert await _close_code(ws) == 4001
    finally:
        await s.close()


async def test_sin_token_configurado_cierra_4001():
    runner = web.AppRunner(bridge_server.make_app("", DUMMY_URL))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    s, ws = await _ws(base, "")
    try:
        assert await _close_code(ws) == 4001
    finally:
        await s.close()
        await runner.cleanup()


@pytest.mark.parametrize("frame", [
    "no es json",
    json.dumps({"livekit_url": "http://x", "room": "r", "token": "t"}),     # no es el LiveKit configurado
    json.dumps({"livekit_url": DUMMY_URL, "room": "r"}),                     # sin token
    json.dumps(["ws://x"]),
])
async def test_primer_frame_invalido_cierra_4002(bridge, frame):
    s, ws = await _ws(bridge)
    try:
        await ws.send_str(frame)
        assert await _close_code(ws) == 4002
    finally:
        await s.close()


async def test_no_pudo_entrar_cierra_4002(bridge, monkeypatch):
    monkeypatch.setattr(bridge_server, "JOIN_TIMEOUT", 2.0)
    s, ws = await _ws(bridge)
    try:
        await ws.send_str(json.dumps({"livekit_url": LK_URL or DUMMY_URL, "room": "r", "token": "x.y.z"}))
        assert await _close_code(ws, 10) == 4002
    finally:
        await s.close()


async def test_solo_entra_al_livekit_configurado():
    runner = web.AppRunner(bridge_server.make_app(TOKEN, "ws://livekit:7880"))
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    s, ws = await _ws(base)
    try:
        await ws.send_str(json.dumps({"livekit_url": "ws://otro:7880", "room": "r", "token": "x.y.z"}))
        assert await _close_code(ws) == 4002
    finally:
        await s.close()
        await runner.cleanup()


# --- Con LiveKit de desarrollo --------------------------------------------------------------------------

def _tok(room, ident, kind=None):
    t = api.AccessToken(LK_KEY, LK_SECRET).with_identity(ident).with_grants(
        api.VideoGrants(room_join=True, room=room))
    if kind:
        t = t.with_kind(kind)
    return t.to_jwt()


def _tone(freq, ph=0, amp=8000):
    return array.array("h", [int(amp * math.sin(2 * math.pi * freq * (ph + i) / RATE)) for i in range(N)])


def _goertzel(samples, freq):
    k = 2 * math.cos(2 * math.pi * freq / RATE)
    s1 = s2 = 0.0
    for x in samples:
        s1, s2 = x + k * s1 - s2, s1
    return s2 * s2 + s1 * s1 - k * s1 * s2


def _rms(b):
    a = array.array("h")
    a.frombytes(b)
    return math.sqrt(sum(x * x for x in a) / max(1, len(a)))


def _dominant(chunks):
    s = array.array("h")
    for c in chunks:
        s.frombytes(c)
    return max((440, 880), key=lambda f: _goertzel(s, f))


class _Agent:
    """Participante que hace de agente: publica audio y registra lo que oye."""
    def __init__(self, room_name):
        self.name = room_name
        self.room = rtc.Room()
        self.src = rtc.AudioSource(RATE, 1)
        self.heard: list[bytes] = []
        self.tasks: list[asyncio.Task] = []

    async def start(self):
        @self.room.on("track_subscribed")
        def _(t, p, part):
            if t.kind == rtc.TrackKind.KIND_AUDIO:
                self.tasks.append(asyncio.create_task(self._listen(t)))
        await self.room.connect(LK_URL, _tok(self.name, "agent-test", "agent"))
        track = rtc.LocalAudioTrack.create_audio_track("agent", self.src)
        await self.room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))

    async def _listen(self, t):
        async for ev in rtc.AudioStream(t, sample_rate=RATE, num_channels=1):
            self.heard.append(bytes(ev.frame.data))

    async def play(self, freq, frames=40):
        nxt = time.monotonic()
        for i in range(frames):
            await self.src.capture_frame(rtc.AudioFrame(_tone(freq, i * N).tobytes(), RATE, 1, N))
            nxt += N / RATE
            await asyncio.sleep(max(0, nxt - time.monotonic()))

    async def stop(self):
        for t in self.tasks:
            t.cancel()
        await self.room.disconnect()


@pytest.fixture
async def call(bridge):
    """Agente falso en una room de prueba y el sidecar falso ya conectado al puente (recibió `ready`)."""
    room = f"qa-wa-media-{uuid.uuid4().hex[:8]}"
    lk = api.LiveKitAPI(url=LK_URL.replace("ws", "http", 1), api_key=LK_KEY, api_secret=LK_SECRET)
    agent = _Agent(room)
    s = ws = None
    try:
        await agent.start()
        s, ws = await _ws(bridge)
        await ws.send_str(json.dumps({"livekit_url": LK_URL, "room": room, "token": _tok(room, "wa-conv0001")}))
        msg = await asyncio.wait_for(ws.receive(), 15)
        assert json.loads(msg.data) == {"type": "ready"}
        yield lk, room, agent, ws
    finally:
        await agent.stop()
        if s:
            await s.close()
        try:
            await lk.room.delete_room(api.DeleteRoomRequest(room=room))
        except Exception:  # noqa: BLE001 - ya borrada
            pass
        await lk.aclose()


@needs_livekit
async def test_tono_de_ida_y_vuelta_a_ritmo_real(call):
    lk, room, agent, ws = call
    rx: list[tuple[float, bytes]] = []

    async def read():
        async for m in ws:
            if m.type == aiohttp.WSMsgType.BINARY:
                rx.append((time.monotonic(), m.data))
    rd = asyncio.create_task(read())

    async def send():
        nxt = time.monotonic()
        for i in range(40):
            await ws.send_bytes(_tone(880, i * N).tobytes())
            nxt += N / RATE
            await asyncio.sleep(max(0, nxt - time.monotonic()))
    try:
        await asyncio.gather(agent.play(440), send())
        await asyncio.sleep(0.5)
    finally:
        rd.cancel()
    del_ = [b for _, b in rx if _rms(b) > 500]
    assert len(del_) > 10 and all(len(b) == N * 2 for _, b in rx)
    assert _dominant(del_) == 440                        # lo del agente llega al sidecar
    heard = [b for b in agent.heard if _rms(b) > 500]
    assert len(heard) > 10 and _dominant(heard) == 880   # lo de quien llama llega al agente
    gaps = [b[0] - a[0] for a, b in zip(rx, rx[1:])]
    assert 0.055 < sum(gaps) / len(gaps) < 0.065         # un cuadro cada 60 ms, con silencio incluido


@needs_livekit
async def test_room_borrada_cierra_4003(call):
    lk, room, agent, ws = call
    await lk.room.delete_room(api.DeleteRoomRequest(room=room))
    assert await _close_code(ws) == 4003


@needs_livekit
async def test_sale_el_agente_cierra_4003(call):
    lk, room, agent, ws = call
    await agent.room.disconnect()
    assert await _close_code(ws) == 4003


@needs_livekit
async def test_cierra_el_sidecar_y_el_puente_sale_de_la_room(call):
    lk, room, agent, ws = call
    await ws.close()
    for _ in range(50):
        parts = await lk.room.list_participants(api.ListParticipantsRequest(room=room))
        if not any(p.identity == "wa-conv0001" for p in parts.participants):
            break
        await asyncio.sleep(0.1)
    else:
        pytest.fail("el puente sigue en la room")


# --- Compose ---------------------------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent


def test_compose_puente_endurecido_y_con_perfil_propio():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    media = services["wa-qr-media"]
    assert media["profiles"] == ["wa-qr-calls"]
    # Sin ports ni env_file: no ve la base ni las claves; solo lo mínimo en el entorno.
    assert "ports" not in media and "env_file" not in media
    assert set(media["environment"]) == {"WA_QR_MEDIA_TOKEN", "LIVEKIT_URL"}
    assert media["read_only"] is True and media["cap_drop"] == ["ALL"]
    assert media["mem_limit"] and media["cpus"] and media["stop_grace_period"] == "20s"
    # Nadie lo espera: ni otro servicio depende de él ni el gw lo necesita para arrancar.
    for name, svc in services.items():
        assert "wa-qr-media" not in (svc.get("depends_on") or {}), name


def test_perfil_del_puente_fuera_de_los_perfiles_por_defecto():
    for name in (".env.example", ".env.dev.example"):
        for line in (ROOT / name).read_text().splitlines():
            if line.startswith("COMPOSE_PROFILES="):
                assert "wa-qr-calls" not in line


def test_dev_hereda_el_puente_y_el_vps_pasa_el_interruptor():
    dev = yaml.safe_load((ROOT / "docker-compose.dev.yml").read_text())["services"]
    assert dev["wa-qr-media"] == {"extends": {"file": "docker-compose.yml", "service": "wa-qr-media"}}
    vps = yaml.safe_load((ROOT / "deploy" / "wa-qr-vps" / "docker-compose.yml").read_text())["services"]
    env = vps["wa-qr"]["environment"]
    assert env["WA_QR_CALLS_ENABLED"].startswith("${WA_QR_CALLS_ENABLED:-false}")
    assert "WA_QR_MEDIA_TOKEN" in env


@pytest.mark.parametrize("url", ["", "http://livekit:7880", "livekit:7880"])
def test_no_arranca_sin_livekit_url_valida(url):
    with pytest.raises(ValueError, match="LIVEKIT_URL"):
        bridge_server.make_app(TOKEN, url)
