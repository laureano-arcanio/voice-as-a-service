"""Puente wa-qr-media: WebSocket del sidecar <-> participante de LiveKit (contrato C del plan de llamadas por QR).

`GET /calls/{conversation_id}` con Bearer `WA_QR_MEDIA_TOKEN`. Primer frame de texto `{livekit_url, room, token}`; el
puente entra a la room, publica y contesta `{"type":"ready"}`. Después, binarios s16le mono 16 kHz de 60 ms en los dos
sentidos (hacia el sidecar a ritmo real, con silencio si no hay audio). Cierres: 1000 normal, 4001 token, 4002 no pudo
entrar, 4003 room cerrada o salió el agente.

Endurecido: no importa `app.config` ni nada de la app, no toca base, `.env` ni clave de LiveKit (el token de la room
llega en el primer frame y sirve solo para esa room).
"""
import asyncio
import collections
import hmac
import json
import logging
import time

from aiohttp import WSMsgType, web
from livekit import rtc

logger = logging.getLogger("wa_qr_media")

TOKEN = web.AppKey("token", str)
LIVEKIT_URL = web.AppKey("livekit_url", str)
CALLS = web.AppKey("calls", set)

RATE = 16000
FRAME_SAMPLES = 960                  # 60 ms
FRAME_BYTES = FRAME_SAMPLES * 2
SILENCE = bytes(FRAME_BYTES)
JOIN_TIMEOUT = 10.0                  # entrar a la room y publicar
FIRST_FRAME_TIMEOUT = 5.0
MAX_BACKLOG = 3                      # cuadros hacia el sidecar: se descarta el más viejo (medido en T1)
SOURCE_QUEUE_MS = 300                # cola del AudioSource hacia LiveKit (medido en T1)
MAX_CALLS = 4                        # conexiones simultáneas del puente; el tope real es WA_QR_MAX_CALLS en la app
MAX_CALL_SECONDS = 3600              # corte duro si el worker y el sidecar no cierran
WS_HEARTBEAT = 20.0
MAX_MSG_BYTES = 1 << 16


class Bridge:
    def __init__(self, ws: web.WebSocketResponse):
        self.ws = ws
        self.room = rtc.Room()
        self.source = rtc.AudioSource(RATE, 1, queue_size_ms=SOURCE_QUEUE_MS)
        self.out: collections.deque[bytes] = collections.deque(maxlen=MAX_BACKLOG)
        self.inbuf = bytearray()
        self.close_code = 1000
        self.closed = asyncio.Event()
        self.tasks: list[asyncio.Task] = []
        self.listening: set[str] = set()

    def finish(self, code: int) -> None:
        if not self.closed.is_set():
            self.close_code = code
            self.closed.set()

    async def join(self, url: str, token: str) -> None:
        @self.room.on("disconnected")
        def _(reason):
            # Room borrada o participante expulsado: cortó el agente o la API.
            self.finish(4003)

        @self.room.on("participant_disconnected")
        def _(participant):
            if participant.kind == rtc.ParticipantKind.PARTICIPANT_KIND_AGENT:
                self.finish(4003)

        @self.room.on("track_subscribed")
        def _(track, pub, participant):
            if track.kind == rtc.TrackKind.KIND_AUDIO and track.sid not in self.listening:
                self.listening.add(track.sid)
                self.tasks.append(asyncio.create_task(self._pump_down(track)))

        await asyncio.wait_for(
            self.room.connect(url, token, options=rtc.RoomOptions(auto_subscribe=True)), JOIN_TIMEOUT)
        track = rtc.LocalAudioTrack.create_audio_track("wa-qr", self.source)
        await asyncio.wait_for(self.room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)), JOIN_TIMEOUT)

    def start_pacing(self) -> None:
        self.tasks.append(asyncio.create_task(self._send_paced()))

    async def _pump_down(self, track) -> None:
        """Audio del agente -> cuadros de 60 ms para el sidecar."""
        buf = bytearray()
        async for ev in rtc.AudioStream(track, sample_rate=RATE, num_channels=1):
            buf += bytes(ev.frame.data)
            while len(buf) >= FRAME_BYTES:
                self.out.append(bytes(buf[:FRAME_BYTES]))
                del buf[:FRAME_BYTES]

    async def _send_paced(self) -> None:
        """Un cuadro cada 60 ms, silencio si no hay audio: el player del sidecar no escribe silencio solo."""
        step = FRAME_SAMPLES / RATE
        nxt = time.monotonic()
        try:
            while not self.closed.is_set():
                await self.ws.send_bytes(self.out.popleft() if self.out else SILENCE)
                nxt += step
                delay = nxt - time.monotonic()
                if delay < -3 * step:      # atrasado (envío lento): no se acumula deuda
                    nxt = time.monotonic()
                await asyncio.sleep(max(0.0, delay))
        except (ConnectionError, RuntimeError):
            self.finish(1000)

    async def push_up(self, data: bytes) -> None:
        """Audio de quien llama -> LiveKit, en cuadros de 60 ms aunque el sidecar mande otro tamaño."""
        self.inbuf += data
        while len(self.inbuf) >= FRAME_BYTES:
            chunk = bytes(self.inbuf[:FRAME_BYTES])
            del self.inbuf[:FRAME_BYTES]
            await self.source.capture_frame(rtc.AudioFrame(chunk, RATE, 1, FRAME_SAMPLES))

    async def close(self) -> None:
        for t in self.tasks:
            t.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        try:
            await self.room.disconnect()
        except Exception:  # noqa: BLE001 - ya cerrada
            pass
        await self.source.aclose()


def _valid_info(info, allowed_url: str) -> bool:
    """Solo entra al LiveKit configurado: quien tenga el Bearer no elige el destino."""
    if not isinstance(info, dict):
        return False
    url, token = info.get("livekit_url"), info.get("token")
    if not isinstance(url, str) or not isinstance(token, str) or not url or not token:
        return False
    return bool(allowed_url) and url == allowed_url


async def handle(request: web.Request) -> web.StreamResponse:
    ws = web.WebSocketResponse(max_msg_size=MAX_MSG_BYTES, heartbeat=WS_HEARTBEAT)
    await ws.prepare(request)
    expected = request.app[TOKEN]
    auth = request.headers.get("Authorization", "")
    # Se acepta el upgrade y se cierra con 4001: el sidecar ve el código, no un 401 de handshake.
    if not expected or not hmac.compare_digest(auth.encode(), f"Bearer {expected}".encode()):
        await ws.close(code=4001)
        return ws
    calls: set = request.app[CALLS]
    if len(calls) >= MAX_CALLS:
        await ws.close(code=4002)
        return ws
    conv = request.match_info["conversation_id"][:36]
    bridge = Bridge(ws)
    calls.add(bridge)
    t0 = time.monotonic()
    try:
        try:
            first = await asyncio.wait_for(ws.receive(), FIRST_FRAME_TIMEOUT)
            info = json.loads(first.data) if first.type == WSMsgType.TEXT else None
        except (asyncio.TimeoutError, ValueError):
            info = None
        if not _valid_info(info, request.app[LIVEKIT_URL]):
            await ws.close(code=4002)
            return ws
        try:
            await bridge.join(info["livekit_url"], info["token"])
        except Exception as e:  # noqa: BLE001 - motivo sin el token
            logger.warning("llamada %s: no pudo entrar a la room (%s)", conv, type(e).__name__)
            await ws.close(code=4002)
            return ws
        await ws.send_str(json.dumps({"type": "ready"}))
        bridge.start_pacing()
        logger.info("llamada %s: puente listo", conv)

        async def reader():
            async for msg in ws:
                if msg.type == WSMsgType.BINARY:
                    await bridge.push_up(msg.data)
                elif msg.type in (WSMsgType.CLOSE, WSMsgType.ERROR):
                    break
            bridge.finish(1000)

        rd = asyncio.create_task(reader())
        try:
            await asyncio.wait_for(bridge.closed.wait(), MAX_CALL_SECONDS)
        except asyncio.TimeoutError:
            bridge.finish(1000)
        rd.cancel()
        if not ws.closed:
            await ws.close(code=bridge.close_code)
        logger.info("llamada %s: cerrada con %s a los %.0f s", conv, bridge.close_code, time.monotonic() - t0)
    finally:
        calls.discard(bridge)
        await bridge.close()
    return ws


async def health(request: web.Request) -> web.Response:
    return web.json_response({"status": "ok"})


async def on_shutdown(app: web.Application) -> None:
    for bridge in list(app[CALLS]):
        bridge.finish(1001)


def make_app(token: str, livekit_url: str) -> web.Application:
    if not livekit_url.startswith(("ws://", "wss://")):
        raise ValueError("falta LIVEKIT_URL (ws:// o wss://): el puente solo entra a ese LiveKit")
    app = web.Application()
    app[TOKEN] = token
    app[LIVEKIT_URL] = livekit_url
    app[CALLS] = set()
    app.router.add_get("/health", health)
    app.router.add_get("/calls/{conversation_id}", handle)
    app.on_shutdown.append(on_shutdown)
    return app
