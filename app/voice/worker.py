import asyncio
import json
import logging
import time
from pathlib import Path

import httpx
import numpy as np
from google.protobuf.duration_pb2 import Duration
from livekit.agents import (
    Agent,
    AgentSession,
    JobContext,
    WorkerOptions,
    cli,
    inference,
    llm,
)
from livekit.agents.voice.agent_activity import _SpeechHandleContextVar
from livekit.plugins import openai, silero
from sqlalchemy import select

from livekit import api, rtc

from ..campaigns.voicemail import VoicemailDetector
from ..config import settings
from ..conversation import analysis, opening_audio, recordings, variables, workflows
from ..conversation.engine import ConversationEngine
from ..conversation.models import Message, TurnAttention, Workflow
from ..conversation.workflow import OFF_TOPIC_REASON
from ..db import get_sessionmaker, utcnow
from ..llm.catalog import get_catalog
from ..llm.prompt import render_conversation
from ..models import CallMode, CallRow, CallStatus, PhoneNumber
from ..runtime import get_conversation_engine
from ..services import calls as call_service
from ..services import campaign_calls, direct_calls, quota
from ..services import handoff as handoff_service
from ..services.errors import Forbidden, NotFound, QuotaExceeded
from . import direct, dtmf
from . import handoff as transfer
from .attention import AttentionWatchdog
from .latency import TurnLatencyTracker
from .speech_text import speech_stream

logger = logging.getLogger("agent")

# Un pedido sin voz mata el engine de vllm-tts (docs/TTS_FINETUNE.md, Trampas 8).
if not (settings.vllm_tts_model and settings.vllm_tts_voice):
    raise RuntimeError("Faltan VLLM_TTS_MODEL y/o VLLM_TTS_VOICE en .env")
openai.tts.AUDIO_STREAM_MODELS.add(settings.vllm_tts_model)


# Si el cliente vuelve a hablar cuando la respuesta sono menos que esto, sigue
# con la misma frase: se deshace el turno aunque haya sonado un pedazo y el
# siguiente lo recibe todo junto. Incluye los 0,55 s de voz que exige para
# cortar al agente (interruption.min_duration en build_session): ~1 s de respuesta.
CONTINUATION_WINDOW = 1.5
# Cuanto se espera a que termine de cerrarse una respuesta cortada.
SETTLE_TIMEOUT = 2.0
# Sleep del watchdog de silencio (turn_attention, app/voice/attention.py): va por separado para que
# los tests de wiring lo aceleren sin tocar el asyncio.sleep del resto del worker.
ATTENTION_SLEEP = asyncio.sleep

# Grabacion por mensaje (record_audio en la definicion, docs/ARQUITECTURA.md): un WAV mono
# por mensaje (cliente y agente por separado) en CALL_RECORDINGS_DIR/<conversation_id>/NNN.wav,
# asociado a ese Message por su numero (Message.recording). El WAV lo escribe
# app/conversation/recordings.py (lo comparte WhatsApp). Mismo sample rate que la
# convencion de audio de WhatsApp (STT_RATE en app/whatsapp/audio.py): voz, no necesita mas.
RECORDING_SAMPLE_RATE = recordings.RECORDING_SAMPLE_RATE
# El WAV del cliente se recorta a lo que el VAD marco como habla (user_state_changed): el stream
# de stt_node es continuo y sin esto cada archivo arrancaba con el playout del agente. El evento
# de inicio de habla llega despues de la primera silaba (min_speech_duration): pre-roll.
RECORDING_PREROLL_SECONDS = 0.3
# Con record_audio y recording_notice, antes de la apertura (docs/features/EQUIPO_TELEFONIA.md). El mismo de las
# llamadas directas.
RECORDING_NOTICE = direct.RECORDING_NOTICE
# Al cerrar, cuanto se espera a los avisos por WhatsApp en curso: el resumen (4 s) mas el envio a Meta.
NOTICE_WAIT_SECONDS = 8.0
# Lo demas de finalize (linea, escrituras en la base) y la limpieza del SDK despues de los callbacks.
SHUTDOWN_MARGIN_SECONDS = 10.0
# Tope del SDK para que el proceso de la llamada termine (shutdown_process_timeout; 10 s por defecto en 1.8): al
# vencer lo mata y, si finalize no llego a escribir, la llamada queda en_curso para siempre. Cubre el peor caso
# de finalize: avisos (8 s) mas margen. La extraccion final ya no se espera aca: la corre la cola de la app
# (app/conversation/analysis.py).
SHUTDOWN_PROCESS_TIMEOUT = NOTICE_WAIT_SECONDS + SHUTDOWN_MARGIN_SECONDS


class _MonoResampler:
    """Frames de un canal a RECORDING_SAMPLE_RATE, mono: misma logica que
    livekit.agents.voice.recorder_io._Track._resample (modulo privado, no se importa)."""

    def __init__(self) -> None:
        self._resampler: rtc.AudioResampler | None = None
        self._source_rate: int | None = None

    def push(self, frame: rtc.AudioFrame) -> list[rtc.AudioFrame]:
        data = np.frombuffer(frame.data, dtype=np.int16).reshape(-1, frame.num_channels)
        mono = data.mean(axis=1).astype(np.int16) if frame.num_channels > 1 else data[:, 0]
        mono_frame = rtc.AudioFrame(
            data=mono.tobytes(), sample_rate=frame.sample_rate, num_channels=1, samples_per_channel=len(mono))
        if frame.sample_rate == RECORDING_SAMPLE_RATE:
            return [mono_frame]
        if self._resampler is None or self._source_rate != frame.sample_rate:
            self._source_rate = frame.sample_rate
            self._resampler = rtc.AudioResampler(
                input_rate=frame.sample_rate, output_rate=RECORDING_SAMPLE_RATE, num_channels=1)
        return self._resampler.push(mono_frame)


async def _pcm_frames(pcm: bytes, sample_rate: int, frame_ms: int = 20):
    """PCM de 16 bits mono en frames de frame_ms."""
    step = sample_rate * frame_ms // 1000 * 2
    for i in range(0, len(pcm), step):
        chunk = pcm[i:i + step]
        yield rtc.AudioFrame(data=chunk, sample_rate=sample_rate, num_channels=1, samples_per_channel=len(chunk) // 2)


class WorkflowAgent(Agent):
    def __init__(self, engine: ConversationEngine, conversation_id: str, latency: TurnLatencyTracker, on_completed,
                 record_dir: Path | None = None, on_handoff=None, attention: AttentionWatchdog | None = None):
        super().__init__(instructions="")
        self.engine = engine
        self.conversation_id = conversation_id
        self.latency = latency
        self.on_completed = on_completed      # on_completed(reason): corta la llamada
        self.on_handoff = on_handoff          # on_handoff(area, announced): pasa la llamada (app/voice/handoff.py)
        self.attention = attention            # watchdog de silencio (turn_attention); None: apagado
        self.end_reason = "completed"           # o OFF_TOPIC_REASON: el agente corto una llamada fuera de tema
        # Un turno a la vez: con preemptive generation LiveKit puede llamar a
        # llm_node antes de cerrar la respuesta anterior, y los dos turnos
        # pisaban el estado (en c5fa81cd quedo guardada una respuesta que no sono).
        self.turn_lock = asyncio.Lock()
        self.last_reply = None                  # SpeechHandle del ultimo turno guardado
        self.last_user_ids: set[str] = set()    # mensajes del cliente que proceso ese turno
        self.consumed: set[str] = set()         # mensajes del cliente ya procesados
        self.played: dict[str, float] = {}      # segundos que sono cada respuesta (speech_id)
        self._speaking: tuple[str, float] | None = None
        # Grabacion por mensaje (None: agent.record_audio en false, no se graba).
        self.record_dir = record_dir
        self._rec_seq = 0
        self._rec_customer = bytearray()        # audio del cliente desde el ultimo turno confirmado
        self._rec_marks: list[tuple[int, bool]] = []  # (offset, hablando) de cada cambio de VAD
        self._rec_user_speaking = False         # VAD: el cliente esta hablando (user_state_changed)
        self._rec_customer_resampler = _MonoResampler()
        self._rec_agent_resampler = _MonoResampler()
        self._rec_pending: tuple[bytes, list[tuple[int, bool]], bytes] | None = None  # (cliente, marcas, agente) sin confirmar
        self._rec_suspend = 0                 # >0: habla el watchdog de silencio; sus avisos no se graban
        self.pending_dtmf: dict[str, str] = {}  # id del mensaje "Marcó …" de reply_keys -> sus digitos

    def stt_node(self, audio, model_settings):
        if self.record_dir is None:
            return super().stt_node(audio, model_settings)
        return super().stt_node(self._tee_customer_audio(audio), model_settings)

    async def _tee_customer_audio(self, audio):
        async for frame in audio:
            for f in self._rec_customer_resampler.push(frame):
                self._rec_push_customer(f.data)
            yield frame

    def _rec_push_customer(self, data: bytes) -> None:
        """Acumula un frame del cliente y, en cada cambio de VAD, deja la marca (offset,
        hablando) para recortar el WAV del turno al habla (_trim_customer)."""
        if not self._rec_marks or self._rec_marks[-1][1] != self._rec_user_speaking:
            self._rec_marks.append((len(self._rec_customer), self._rec_user_speaking))
        self._rec_customer.extend(data)

    def tts_node(self, text, model_settings):
        """El texto del LLM pasa por el normalizador (numeros, horas, emails en palabras; app/voice/speech_text.py)
        antes del TTS. Los avisos del watchdog de silencio (_rec_suspend) no se graban: su tee
        pisaría el audio del turno pendiente (docs/features/ATENCION_TURNO.md, "Grabación")."""
        audio = super().tts_node(speech_stream(text, self.language()), model_settings)
        return audio if self.record_dir is None or self._rec_suspend else self._tee_agent_audio(audio)

    def language(self) -> str:
        state = self.engine.store.get(self.conversation_id)
        try:
            return self.engine.workflow(state).agent.language if state else "es"
        except KeyError:
            return "es"

    def opening_frames(self, pcm: bytes):
        """La apertura pregenerada como frames para session.say(audio=...): no pasa por tts_node,
        asi que se graba aca como el saludo sintetizado en vivo."""
        frames = _pcm_frames(pcm, opening_audio.SAMPLE_RATE)
        return frames if self.record_dir is None else self._tee_agent_audio(frames)

    async def _tee_agent_audio(self, frames):
        agent_audio = bytearray()
        try:
            async for frame in frames:
                for f in self._rec_agent_resampler.push(frame):
                    agent_audio.extend(f.data)
                yield frame
        finally:
            # No se escribe todavia: si settle_last_reply deshace este turno (respuesta
            # interrumpida apenas empezada), este audio tiene que volver al turno siguiente,
            # no quedar en un WAV de un turno que el motor ya fusiono con otro.
            self._rec_pending = (bytes(self._rec_customer), list(self._rec_marks), bytes(agent_audio))
            self._rec_customer.clear()
            self._rec_marks.clear()

    def _commit_audio(self, audio: bytes) -> int | None:
        """Un WAV con ese audio (ya resampleado); devuelve su numero de secuencia, o None
        si no hay nada que grabar."""
        if not audio:
            return None
        self._rec_seq += 1
        recordings.write_wav(self.record_dir / f"{self._rec_seq:03d}.wav", audio)
        return self._rec_seq

    @staticmethod
    def _trim_customer(audio: bytes, marks: list[tuple[int, bool]]) -> bytes:
        """Solo lo hablado: del primer tramo marcado como habla (menos el pre-roll, que tapa
        la demora del evento de VAD) al fin del ultimo. Las pausas entre tramos quedan; el
        silencio previo (playout del agente) y el posterior (latencia y sintesis), no."""
        spans = []
        for i, (offset, speaking) in enumerate(marks):
            if speaking:
                end = marks[i + 1][0] if i + 1 < len(marks) else len(audio)
                spans.append((offset, end))
        if not spans:
            return b""
        preroll = int(RECORDING_PREROLL_SECONDS * RECORDING_SAMPLE_RATE) * 2  # 16 bits, mono
        return audio[max(0, spans[0][0] - preroll):spans[-1][1]]

    def _commit_turn(self, customer_audio: bytes, marks: list[tuple[int, bool]], agent_audio: bytes) -> None:
        """Un WAV por lado (el cliente: lo que hablo desde el turno anterior, sin los silencios;
        el agente: esta respuesta o el saludo en el primer turno), asociados al mensaje de cada
        uno (_tag_recording). Se llama solo para un turno ya confirmado (no retractado)."""
        user_seq = self._commit_audio(self._trim_customer(customer_audio, marks))
        assistant_seq = self._commit_audio(agent_audio)
        if user_seq is not None or assistant_seq is not None:
            self._tag_recording(user_seq, assistant_seq)

    def _tag_recording(self, user_seq: int | None, assistant_seq: int | None) -> None:
        """Guarda el numero de archivo en el ultimo mensaje de cada rol (ya persistidos por
        engine.process_turn: el guardado de este turno paso por el, llm_node solo cierra el
        TTS despues). Busca desde el final para no leer toda la conversacion."""
        state = self.engine.store.get(self.conversation_id)
        if state is None:
            return
        remaining = {k: v for k, v in {"assistant": assistant_seq, "user": user_seq}.items() if v is not None}
        for m in reversed(state.messages):
            if m.role in remaining:
                m.recording = remaining.pop(m.role)
                if not remaining:
                    break
        self.engine.store.save(state)

    def record_pcm(self, pcm16k: bytes) -> int | None:
        """Un WAV suelto (lo hablado con la persona en una derivacion, a 16 kHz): su numero, o None sin grabacion."""
        if self.record_dir is None:
            return None
        return self._commit_audio(pcm16k)

    def flush_recording(self) -> None:
        """Al cortar: confirma el ultimo turno si quedo pendiente y, si el cliente hablo
        despues sin que el agente respondiera, ese resto tambien queda en un archivo (sin
        esto se perdia el final de la llamada). Ese resto no tiene mensaje propio (el motor
        nunca llego a procesarlo): queda sin asociar."""
        if self.record_dir is None:
            return
        if self._rec_pending is not None:
            self._commit_turn(*self._rec_pending)
            self._rec_pending = None
        if self._rec_customer:
            self._commit_audio(self._trim_customer(bytes(self._rec_customer), self._rec_marks))
            self._rec_customer.clear()
            self._rec_marks.clear()

    async def on_enter(self):
        self.session.on("agent_state_changed", self.on_agent_state)
        self.session.on("user_state_changed", self.on_user_state)

    def on_user_state(self, ev) -> None:
        # VAD: marca que frames del stream continuo son habla del cliente (_rec_push_customer).
        self._rec_user_speaking = ev.new_state == "speaking"
        # Voz de la persona: la ventana de silencio arranca de nuevo, aunque suene un aviso
        # (docs/features/ATENCION_TURNO.md). No pasa por on_agent_state: ese evento también lo
        # disparan los avisos del propio watchdog y re-armarian la ventana en loop.
        if self.attention is not None and ev.new_state == "speaking":
            self.attention.reset()

    def on_agent_state(self, ev) -> None:
        # Pausa o corte por voz del cliente = sale de "speaking".
        speech = self.session.current_speech
        if ev.old_state == "speaking" and self._speaking:
            speech_id, since = self._speaking
            self.played[speech_id] = self.played.get(speech_id, 0.0) + ev.created_at - since
            self._speaking = None
        if ev.new_state == "speaking" and speech is not None:
            self._speaking = (speech.id, ev.created_at)

    async def llm_node(self, chat_ctx, tools, model_settings):
        # Turno real en curso: sin avisos hasta que la respuesta termine de sonar (el done-callback
        # de abajo vuelve a armar la ventana; docs/features/ATENCION_TURNO.md).
        if self.attention is not None:
            self.attention.disarm()
        # La respuesta en curso: LiveKit no la expone en llm_node, es la misma
        # context var privada que usa Agent internamente. Sirve para juntar el
        # tiempo del LLM con el EOU y el TTS del turno, y para saber cuanto sono.
        speech = _SpeechHandleContextVar.get(None)
        started = time.perf_counter()
        first_text: float | None = None
        chunks: asyncio.Queue[str | None] = asyncio.Queue()

        async def run():
            try:
                return await self.run_turn(chat_ctx, speech, chunks.put_nowait)
            finally:
                chunks.put_nowait(None)

        # El mensaje va al TTS a medida que el LLM lo escribe; el turno termina
        # (validacion y guardado) cuando llega el resto del JSON. Si LiveKit
        # descarta la respuesta a mitad de camino, se cancela sin guardar.
        task = asyncio.create_task(run())
        try:
            while (text := await chunks.get()) is not None:
                if first_text is None:
                    first_text = time.perf_counter() - started
                yield text
            state, turn = await task
            if turn.repeat and first_text is None and turn.assistant_message:
                # Repetición (repeat_last_reply): el LLM no escribió texto en este turno, así que la última
                # respuesta (la puso el motor) se empuja al TTS por el mismo camino del stream. Si el modelo
                # habló antes de la herramienta, no se agrega nada: no se duplica el audio.
                first_text = time.perf_counter() - started
                yield turn.assistant_message
        finally:
            if not task.done():
                task.cancel()
        self.latency.on_llm(speech.id if speech else None, first_text, time.perf_counter() - started)
        if speech is not None:
            speech.add_done_callback(self.on_reply_done)
            if self.attention is not None:
                # Ventana nueva cuando la respuesta termina de sonar (interrumpida o no): el
                # turno volvió a la persona.
                speech.add_done_callback(lambda _: self.attention.arm())
            if turn.status == "completed":
                self.end_reason = turn.end_reason or "completed"
                speech.add_done_callback(self.on_final_reply_done)
        elif self.attention is not None:
            self.attention.arm()     # sin SpeechHandle no hay done-callback: arma ya
        if turn.handoff and self.on_handoff is not None:
            # Despues de que suena lo que haya dicho el LLM (si solo llamo a transfer_call, nada).
            announced = bool(turn.assistant_message.strip())
            if speech is not None:
                speech.add_done_callback(lambda _: self.on_handoff(turn.handoff, announced))
            else:
                self.on_handoff(turn.handoff, announced)
        logger.info("turn %s status=%s handoff=%s", self.conversation_id, turn.status, turn.handoff)

    async def run_turn(self, chat_ctx, speech, on_message):
        async with self.turn_lock:
            await self.settle_last_reply()
            user_items = [item for item in chat_ctx.items
                          if getattr(item, "role", None) == "user" and item.text_content and item.id not in self.consumed]
            # Un turno que son solo teclas (reply_keys) queda marcado; con una frase en el mismo turno, va unido y sin
            # marca, como dos frases seguidas.
            keys = self.pending_dtmf.pop(user_items[0].id, None) if len(user_items) == 1 else None
            result = await self.engine.process_turn(
                self.conversation_id, " ".join(item.text_content for item in user_items), on_message=on_message,
                dtmf=keys, analyze=False)     # la extraccion final la corre la cola de la app (analysis.py)
            self.last_reply = speech
            self.last_user_ids = {item.id for item in user_items}
            self.consumed |= self.last_user_ids
            return result

    async def settle_last_reply(self) -> None:
        """Si la respuesta anterior se corto antes de sonar o apenas empezada, el
        cliente seguia con la misma frase: se deshace ese turno y sus mensajes
        (y, si se graba, su audio) vuelven a entrar en este. Si no, el principio
        quedaba procesado dos veces y el agente contestaba cada pedazo."""
        prev = self.last_reply
        if prev is None or not prev.interrupted:
            if self._rec_pending is not None:
                self._commit_turn(*self._rec_pending)
                self._rec_pending = None
            return
        if not prev.done():
            try:
                await asyncio.wait_for(prev.wait_for_playout(), SETTLE_TIMEOUT)
            except asyncio.TimeoutError:
                logger.warning("reply %s not done after %ss", prev.id, SETTLE_TIMEOUT)
        self.last_reply = None
        played = self.played.get(prev.id, 0.0)
        # El audio de esta respuesta ya termino de sintetizarse para cuando wait_for_playout
        # resuelve (o prev.done() ya era true), asi que _tee_agent_audio ya dejo su pendiente.
        pending = self._rec_pending
        self._rec_pending = None
        if played < CONTINUATION_WINDOW and self.engine.retract_last_turn(self.conversation_id):
            self.consumed -= self.last_user_ids
            if pending is not None:
                self._rec_customer[0:0] = pending[0]
                self._rec_marks = list(pending[1]) + [(off + len(pending[0]), s) for off, s in self._rec_marks]
            logger.info("turn retracted %s (reply interrupted after %.2fs)", self.conversation_id, played)
        elif pending is not None:
            self._commit_turn(*pending)

    def reply_keys(self, digits: str) -> None:
        """Teclas de quien llama como turno del usuario (app/voice/dtmf.py): entra por llm_node como una frase dicha.
        No corta lo que esta sonando: generate_reply se encola detras."""
        message = llm.ChatMessage(role="user", content=[dtmf.text(digits)])
        self.pending_dtmf[message.id] = digits
        if self.attention is not None:
            self.attention.reset()     # marcó una tecla: ventana nueva (docs/features/ATENCION_TURNO.md)
        self.session.generate_reply(user_input=message)

    def on_reply_done(self, speech) -> None:
        for item in speech.chat_items:
            if (e2e := (getattr(item, "metrics", None) or {}).get("e2e_latency")) is not None:
                self.latency.on_e2e(speech.id, e2e)

    def on_final_reply_done(self, speech) -> None:
        # Se corta cuando la despedida termina de sonar; si el cliente la
        # interrumpio, sigue hablando y el turno siguiente decide. Una llamada
        # fuera de tema se corta igual: el que llama suele hablar encima.
        if not speech.interrupted or self.end_reason == OFF_TOPIC_REASON:
            self.on_completed(self.end_reason)


# Voces que sirve vllm-tts, cacheadas VOICES_TTL s: si cambia el checkpoint, el
# worker se entera sin reiniciar.
VOICES_TTL = 60
_voices: tuple[float, set[str]] | None = None


async def served_voices() -> set[str] | None:
    """Voces del checkpoint de vllm-tts (GET /audio/voices), sin "default". None si no responde."""
    global _voices
    if _voices is None or time.monotonic() - _voices[0] > VOICES_TTL:
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                r = await client.get(f"{settings.vllm_tts_base_url}/audio/voices",
                                     headers={"Authorization": f"Bearer {settings.vllm_api_key}"})
                r.raise_for_status()
            _voices = (time.monotonic(), set(r.json()["voices"]) - {"default"})
        except Exception:
            logger.exception("no se pudieron leer las voces de vllm-tts")
            return None
    return _voices[1]


async def resolve_voice(workflow: Workflow, override: str | None = None) -> str:
    """La voz elegida para la llamada (override, desde la UI) o la del agente
    (agent.voice), si vllm-tts la sirve; si no, VLLM_TTS_VOICE. Una voz inexistente daria
    400 en cada frase de la llamada."""
    voice = override or workflow.agent.voice
    if not voice or voice == settings.vllm_tts_voice:
        return settings.vllm_tts_voice
    served = await served_voices()
    if served is not None and voice not in served:
        logger.error("voz %r del agente %s no esta en vllm-tts (%s); uso %r",
                     voice, workflow.id, sorted(served), settings.vllm_tts_voice)
        return settings.vllm_tts_voice
    return voice


def attention_session_params(turn_attention: TurnAttention | None) -> dict:
    """Los params de `AgentSession` que cambia turn_attention (build_session): con la función
    activa, el timer de ausencia de LiveKit se apaga (nada escucha su evento `away` y el watchdog
    propio es el único dueño de la ventana); con `stt_retry`, el timeout de transcripción prende el
    evento `user_transcription_timeout`. Sin la función: vacío, comportamiento actual."""
    if turn_attention is None or not turn_attention.enabled:
        return {}
    params: dict = {"user_away_timeout": None}
    if turn_attention.stt_retry:
        params["transcription_timeout"] = turn_attention.transcription_timeout_ms / 1000
    return params


def build_session(voice: str, conversation_id: str | None = None,
                  turn_attention: TurnAttention | None = None) -> AgentSession:
    """conversation_id: va en X-Atentina-Conversation-Id a vllm-llm, para que el balanceador (llm-lb) mande toda
    la llamada a la misma replica (app/llm/client.py hace lo mismo con los turnos del motor).
    turn_attention: el bloque de la definición (None o apagado: nada cambia)."""
    vad = silero.VAD.load(min_silence_duration=0.45, min_speech_duration=0.2)
    affinity = {"extra_headers": {"X-Atentina-Conversation-Id": conversation_id}} if conversation_id else {}
    default_llm = get_catalog().default()
    # STT y TTS: los mismos clientes que las llamadas directas (app/voice/direct.py).
    return AgentSession(
        vad=vad,
        turn_handling={
            # v1-mini corre en el proceso (livekit-local-inference, pesos en el
            # wheel, ~27 ms por prediccion en CPU). Sin fijarlo, en modo dev o en
            # LiveKit Cloud usa v1, que va al gateway de inferencia de Cloud.
            "turn_detection": inference.TurnDetector(version="v1-mini"),
            "endpointing": {"min_delay": settings.voice_min_endpointing_delay,
                            "max_delay": settings.voice_max_endpointing_delay},
            # 0,55 s de voz para registrar una interrupcion; sin fijarlo, LiveKit usa 0,5.
            "interruption": {"min_duration": 0.55},
        },
        stt=direct.stt_client(vad),
        # De relleno: AgentSession pide un llm, pero cada turno lo contesta el motor (llm_node). Los datos son los
        # del modelo default del catalogo.
        llm=openai.LLM(model=default_llm.model, base_url=default_llm.server.base_url,
                       api_key=default_llm.server.api_key, **affinity),
        tts=direct.tts_client(voice),
        **attention_session_params(turn_attention),
    )


def full_call_headers(metadata: dict, conversation_id: str) -> dict[str, str]:
    """Header para que Asterisk grabe la saliente completa (extensions.conf, line-record), si el numero de origen
    la tiene (metadata de calls.prepare_call). Solo en la pierna del cliente o contacto, nunca en las del equipo."""
    return {"X-Atentina-Rec": conversation_id} if metadata.get("record_full_call") else {}


async def outbound_trunk_id(lkapi: api.LiveKitAPI) -> str:
    """ID del trunk SIP saliente: LIVEKIT_SIP_TRUNK_ID o, si esta vacio, el que se llama
    LIVEKIT_SIP_OUTBOUND_TRUNK_NAME (el de `make livekit-sip`). Con LiveKit propio el ID
    cambia en cada reinicio del host, por eso se busca por nombre y no se cachea."""
    if settings.livekit_sip_trunk_id:
        return settings.livekit_sip_trunk_id
    trunks = await lkapi.sip.list_outbound_trunk(api.ListSIPOutboundTrunkRequest())
    for trunk in trunks.items:
        if trunk.name == settings.livekit_sip_outbound_trunk_name:
            return trunk.sip_trunk_id
    raise RuntimeError(
        f"No hay trunk SIP saliente '{settings.livekit_sip_outbound_trunk_name}' en LiveKit: "
        "correr `make livekit-sip` (o poner LIVEKIT_SIP_TRUNK_ID en .env)"
    )


async def say_and_hang_up(ctx: JobContext, text: str, voice: str, reason: str) -> None:
    """Avisa con una frase y corta. Para la entrante que el tier no deja atender."""
    session = build_session(voice)
    try:
        await session.start(agent=Agent(instructions=""), room=ctx.room)
        await asyncio.wait_for(session.say(text, allow_interruptions=False).wait_for_playout(), 20)
    except Exception:
        logger.exception("no se pudo avisar antes de cortar (%s)", reason)
    finally:
        await ctx.delete_room()
        ctx.shutdown(reason=reason)


async def entrypoint(ctx: JobContext):
    await ctx.connect()
    metadata = json.loads(ctx.job.metadata or "{}")
    engine = get_conversation_engine()
    sessions = get_sessionmaker()
    if metadata.get("direct"):
        # Saliente directa de una persona del equipo (docs/features/EQUIPO_TELEFONIA.md): sin agente ni AgentSession.
        await direct.run_outbound(ctx, metadata, sessions=sessions, store=engine.store,
                                  trunk_id=lambda: outbound_trunk_id(ctx.api))
        return

    conversation_id = metadata.get("conversation_id")
    wa_qr = bool(metadata.get("wa_qr"))
    dialed = caller_number = None
    team_started: float | None = None   # entrante al equipo que paso al agente: los minutos corren desde ahi
    team_attempts = 0                    # sus intentos a celulares: la derivacion del agente sigue la numeracion
    if conversation_id is None:
        # Entrante: la despacha la dispatch rule de LiveKit, sin metadata. Se rutea por
        # el numero marcado al agente de ese numero (y en WhatsApp, por la regla del
        # contacto que llama), con los limites de su cliente.
        caller = await ctx.wait_for_participant()
        dialed = caller.attributes.get("sip.trunkPhoneNumber")
        caller_number = caller.attributes.get("sip.phoneNumber")
        try:
            with sessions() as s:
                # En una llamada de WhatsApp, el inbound trunk mapea el header
                # X-WA-Meta-Wacid a este atributo (scripts/livekit_sip_setup.py).
                # atentina.line: el canal de Asterisk (header X-Atentina-Line), el nombre de la grabacion completa.
                inbound = call_service.start_inbound(s, engine, dialed, caller.attributes.get("sip.phoneNumber"),
                                                     wa_id=caller.attributes.get("wa.wacid"),
                                                     line_id=caller.attributes.get("atentina.line"))
        except NotFound as e:
            logger.error("entrante a %s sin atender: %s", dialed, e.message)
            await ctx.delete_room()
            ctx.shutdown(reason=e.code)
            return
        except Forbidden as e:
            # Numero bloqueado por el cliente (blocked_numbers) o bucle del equipo (team_loop): se corta sin atender.
            logger.info("entrante a %s rechazada (%s): se corta", dialed, e.code)
            await ctx.delete_room()
            ctx.shutdown(reason=e.code)
            return
        except QuotaExceeded as e:
            logger.warning("entrante a %s rechazada por el tier: %s", dialed, e.code)
            await say_and_hang_up(ctx, settings.quota_reject_message, settings.vllm_tts_voice, e.code)
            return
        conversation_id, mode = inbound.conversation_id, CallMode.entrante
        if inbound.team is not None:
            # Numero que atiende el equipo (app/voice/direct.py). Si nadie atiende y el respaldo es el agente del
            # numero, la conversacion pasa a el y sigue aca, en la misma room.
            def to_agent() -> bool:
                with sessions() as s:
                    team_opening = direct_calls.fallback_to_agent(s, engine, inbound.conversation_id,
                                                                  inbound.team.agent_id, caller_number)
                fallback["opening"] = team_opening
                return team_opening is not None

            fallback: dict = {}

            team = await direct.run_inbound_team(
                ctx, inbound, customer=caller.identity, caller=caller_number or "", dialed=dialed or "",
                sessions=sessions, store=engine.store, to_agent=to_agent, trunk_id=lambda: outbound_trunk_id(ctx.api))
            if team is None:
                return
            team_started, team_attempts = team
    else:
        # Llamada de WhatsApp por QR: la despacha la app (calls.start_wa_qr) y el puente entra a la room como la
        # persona; cuenta como una entrante (minutos, reportes).
        mode = (CallMode.entrante if wa_qr
                else CallMode.celular if metadata.get("trial")
                else CallMode.saliente if metadata.get("phone")
                else CallMode.loadtest if metadata.get("loadtest")
                else CallMode.web if metadata.get("call_link_id") else CallMode.prueba)
    state = engine.store.get(conversation_id)
    # Con el respaldo del equipo, la apertura del agente va despues de lo que se hablo en la espera.
    opening = fallback["opening"] if team_started is not None else state.messages[0].text
    phone = metadata.get("phone")
    # Prueba del panel: no hay quien llame; el número simulado queda en progress.call y también es el
    # `cliente` de la derivación, como en una llamada real.
    # En la de WhatsApp por QR no hay `phone` (marcaria por SIP): quien llama viene en `caller`.
    caller_number = caller_number or (metadata.get("caller") if wa_qr else None) or phone or (state.progress.call or {}).get("phone") or ""

    def update_call(**values) -> None:
        with sessions() as s:
            call_service.update_call(s, conversation_id, **values)

    workflow = engine.workflow(state)
    voice = await resolve_voice(workflow, metadata.get("voice"))
    logger.info("llamada %s (%s): agente %s v%s, voz %s", conversation_id, mode, state.agent_id,
                state.agent_version, voice)
    record_dir = settings.call_recordings_dir / conversation_id if workflow.record_audio else None
    # Derivacion a personas (app/voice/handoff.py): las areas del agente quedan en la conversacion, como las ve
    # el LLM. No en el loadtest, la demo ni las campañas (metadata "handoff").
    handoff_cfg = workflow.handoff
    areas: list[dict] = []
    if handoff_cfg and handoff_cfg.areas and metadata.get("handoff", True) and state.client_id:
        with sessions() as s:
            areas = handoff_service.call_areas(s, state.client_id, handoff_cfg)
        if areas:
            state = engine.store.get(conversation_id)
            state.progress.handoff_areas = areas
            engine.store.save(state)
    # Atención del turno (turn_attention en la definición; docs/features/ATENCION_TURNO.md). None o
    # apagada: nada cambia. En el loadtest queda apagada (metadata, como handoff): los avisos
    # contaminarían la medición de capacidad.
    attention_cfg = (workflow.turn_attention if workflow.turn_attention is not None
                     and not metadata.get("loadtest") else None)
    session = build_session(voice, conversation_id, attention_cfg)
    latency = TurnLatencyTracker()
    session.on("metrics_collected", lambda ev: latency.on_metrics(ev.metrics))
    started_at: float | None = None
    end = direct.CallEnd()   # hora del corte: lo que tarda finalize (avisos) no suma segundos
    watchdogs: list[asyncio.Task] = []   # corte por minutos del tier y por duracion maxima
    # Derivacion en curso, su lado de LiveKit y los avisos por WhatsApp, que siguen aunque el cliente corte.
    current: dict = {"transfer": None, "line": None, "attempts": team_attempts, "notices": [], "handoffs": 0}
    # Watchdog de silencio (turn_attention): se crea abajo, cuando ya están hang_up y run_transfer;
    # None con la función apagada o en el loadtest. finalize lo cierra.
    attention: AttentionWatchdog | None = None
    # Progreso de la derivacion en la pantalla (tema handoff_status): solo si prepare_call lo pidio (prueba del
    # panel con nombres, link sin nombres); nunca por telefono ni en la demo (docs/features/EQUIPO_TELEFONIA.md).
    progress_mode = metadata.get("handoff_progress")
    progress_data = direct.DataSender(ctx.room) if progress_mode in ("names", "anonymous") else None
    # Teclas que marca quien llama (app/voice/dtmf.py), un agrupador por llamada.
    keys = dtmf.KeyLog(sessions=sessions, store=engine.store, conversation_id=conversation_id)

    async def wait_notices() -> None:
        """Hasta NOTICE_WAIT_SECONDS, tambien por los que aparezcan mientras tanto. Es de mejor esfuerzo."""
        deadline = time.monotonic() + NOTICE_WAIT_SECONDS
        while pending := [task for task in current["notices"] if not task.done()]:
            left = deadline - time.monotonic()
            if left <= 0:
                logger.warning("llamada %s: %d avisos sin terminar", conversation_id, len(pending))
                return
            await asyncio.wait(pending, timeout=left)

    async def finalize(reason: str = ""):
        agent_keys.close()
        if attention is not None:
            attention.close()   # ventana del watchdog de silencio (turn_attention): se apaga al cortar
        for task in watchdogs:
            task.cancel()
        if (tr := current["transfer"]) is not None:
            tr.close()
        if current["line"] is not None:
            await current["line"].aclose()
        agent.flush_recording()
        # La extraccion final no se espera aca: la corre la cola de la app con reintentos, aunque este proceso
        # muera. analysis.end es la ultima escritura del worker sobre la conversacion (el store reescribe fields,
        # messages y progress enteros: despues, la app extrae y guarda).
        try:
            await wait_notices()
        finally:
            analysis.end(sessions, conversation_id)
        with sessions() as s:
            call = s.get(CallRow, conversation_id)
            if call is None or call.status == CallStatus.fallida:
                return
            # Cortada desde la API (call_service.hang_up): ese motivo ya quedo puesto y gana.
            call_service.update_call(
                s, conversation_id, status=CallStatus.finalizada, ended_reason=(call.ended_reason or reason or "")[:128],
                ended_at=end.ended_at(), duration_seconds=end.seconds(started_at), latency=latency.summary())
            # Intento de una campaña de voz: atendio si la llamada llego a conectarse.
            if started_at:
                campaign_calls.close_attempt(s, conversation_id, "answered")
            else:
                campaign_calls.close_attempt(s, conversation_id, "failed",
                                             error={"message": "La llamada terminó sin conectarse", "reason": reason})
            s.commit()

    ctx.add_shutdown_callback(finalize)

    def fail(error: str, reason: str, result: str = "failed", sip_status: int | None = None):
        # WhatsApp por QR: una llamada que ya tiene motivo (la cerro call_end del sidecar o la API) lo conserva.
        closed = None
        if wa_qr:
            with sessions() as s:
                closed = s.scalar(select(CallRow.ended_reason).where(CallRow.conversation_id == conversation_id))
        if not closed:
            update_call(status=CallStatus.fallida, error=error[:2000], ended_reason=reason, ended_at=utcnow(),
                        sip_status=sip_status)
        # Intento de una campaña de voz: ocupado, no atiende, numero inexistente... (plan, seccion 5).
        with sessions() as s:
            campaign_calls.close_attempt(s, conversation_id, result,
                                         error={"message": error[:500], "reason": reason, "sip_status": sip_status})
            s.commit()
        ctx.shutdown(reason=reason)

    ending: dict = {"reason": None}   # quien corta primero: el agente (hang_up) o el cliente (on_participant_left)

    async def hang_up(reason: str = "completed"):
        if ending["reason"]:
            return
        ending["reason"] = reason
        end.mark()
        # El motivo queda en la llamada antes de cerrar la room: al cerrarla, la salida del cliente o "room
        # disconnected" ganan el shutdown y la llamada que cortó el agente quedaba como customer_hangup.
        # finalize respeta un ended_reason ya puesto (igual que el corte desde la API).
        with sessions() as s:
            call = s.get(CallRow, conversation_id)
            if call is not None and not call.ended_reason:
                call_service.update_call(s, conversation_id, ended_reason=reason[:128])
        await ctx.delete_room()
        ctx.shutdown(reason=reason)

    async def say_end_and_hang_up(reason: str):
        session.interrupt()
        try:
            await asyncio.wait_for(
                session.say(settings.quota_end_message, allow_interruptions=False).wait_for_playout(), 15)
        except Exception:
            logger.exception("no se pudo avisar el corte (%s)", reason)
        await hang_up(reason)

    async def quota_watchdog():
        """Corte duro: cuando al cliente se le acaban los minutos del mes (contando
        esta y sus otras llamadas en curso), avisa y corta."""
        while True:
            await asyncio.sleep(settings.quota_check_seconds)
            with sessions() as s:
                remaining = call_service.call_remaining_seconds(s, conversation_id)
            if remaining is not None and remaining <= 0:
                logger.warning("llamada %s: sin minutos del tier, se corta", conversation_id)
                await say_end_and_hang_up("quota_exhausted")
                return

    async def duration_limit(seconds: int):
        await asyncio.sleep(seconds)
        logger.info("llamada %s: duracion maxima (%ss), se corta", conversation_id, seconds)
        await say_end_and_hang_up("max_duration")

    # En el loadtest no se corta al completar: si no, cada llamada duraria
    # distinto segun lo que conteste el caller y la carga no seria comparable
    # entre runs. Corta el caller despues de sus turnos.
    if metadata.get("loadtest"):
        on_completed = lambda reason: logger.info("loadtest %s: workflow completo, sigue la llamada", conversation_id)
    else:
        on_completed = lambda reason: asyncio.create_task(hang_up(reason))
    def customer_identity() -> str | None:
        return next((p.identity for p in ctx.room.remote_participants.values()
                     if not p.identity.startswith((transfer.PERSON_PREFIX, direct_calls.USER_PREFIX))), None)

    def company_number() -> str:
        """Caller ID del tramo a la persona: el numero de la empresa por el que entro o salio la llamada; en
        las de WhatsApp y web, el primero del cliente (plan 4.6). Asterisk igual pone un numero de la cuenta."""
        if dialed or metadata.get("from_number"):
            return dialed or metadata["from_number"]
        with sessions() as s:
            return s.scalar(select(PhoneNumber.e164).where(PhoneNumber.client_id == state.client_id)
                            .order_by(PhoneNumber.created_at).limit(1)) or ""

    def add_message(role: str, text: str, person: str | None = None, leg: str | None = None,
                    pcm: bytes | None = None) -> None:
        """Lo que dice el agente durante la derivacion y lo que se habla con la persona, en la conversacion.
        Un aviso del agente seguido de otro va en el mismo mensaje, salvo detras del turno que derivo."""
        st = engine.store.get(conversation_id)
        if st is None:
            return
        last = st.messages[-1] if st.messages else None
        # El turno que llamo a transfer_call queda solo: los avisos van despues, como resultado de la derivacion.
        # Si el modelo no dijo nada, el aviso de transferencia es lo que dijo ese turno.
        if (role == "assistant" and not leg and last is not None and last.role == "assistant"
                and not last.handoff_leg and (not last.handoff or not last.text.strip())):
            last.text = f"{last.text} {text}".strip()
        else:
            st.messages.append(Message(role=role, text=text, person=person, handoff_leg=leg,
                                       recording=agent.record_pcm(pcm) if pcm else None))
        engine.store.save(st)

    async def handoff_summary() -> str:
        st = engine.store.get(conversation_id)
        llm = engine.llms.for_turn(workflow, 1 + sum(m.role == "user" for m in st.messages), st.client_id)
        return await transfer.summarize(llm, render_conversation(st), transfer.summary_prompt(workflow))

    def team_vars() -> dict:
        # Whisper y plantillas al equipo: con las ocultas (la ficha para quien atiende) y las del sistema.
        return variables.message_values(engine.store.get(conversation_id), workflow)

    def contact_vars() -> dict:
        # Mensajes al contacto: quedan en la conversacion que lee el LLM, sin las ocultas.
        st = engine.store.get(conversation_id)
        return {**variables.visible(st), **variables.system_values(st, workflow)} if st is not None else {}

    def spawn_notice(coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        current["notices"].append(task)
        return task

    async def run_transfer(area_name: str, announced: bool) -> None:
        if attention is not None:
            attention.disarm()   # derivación en curso: sin avisos; se re-arma si vuelve el agente
        if current["transfer"] is not None:
            return
        customer = customer_identity()
        if customer is None:
            # Ya corto: no hay a quien conectar, pero un aviso sale igual.
            spawn_notice(transfer.Transfer(
                sessions=sessions, line=None, conversation_id=conversation_id, client_id=state.client_id, areas=areas,
                customer="", caller=caller_number, summary=handoff_summary, get_vars=team_vars,
                get_contact_vars=contact_vars, spawn_notice=spawn_notice).notify_only(area_name))
            return
        session.input.set_audio_enabled(False)   # el agente no le contesta al cliente mientras espera
        agent_keys.close()     # un grupo a medio marcar no llega al agente: desde aca las teclas son de la linea
        tr = None
        resumed = False   # el agente retomó la llamada (ya sonó su mensaje de vuelta): ventana nueva al salir
        try:
            if current["line"] is None:
                current["line"] = transfer.RoomLine(
                    ctx, session, customer=customer, trunk_id=await outbound_trunk_id(ctx.api),
                    caller_id=company_number(), hold_music=handoff_cfg.hold_music,
                    max_call_seconds=settings.call_max_duration_seconds)
            line = current["line"]
            current["handoffs"] += 1
            on_progress = ((lambda snap: progress_data.send("handoff_status", snap, to=[customer]))
                           if progress_data is not None else None)
            tr = current["transfer"] = transfer.Transfer(
                sessions=sessions, line=line, conversation_id=conversation_id, client_id=state.client_id,
                areas=areas, customer=customer, caller=caller_number, summary=handoff_summary,
                on_message=add_message, hang_up=hang_up, hold_music=handoff_cfg.hold_music.enabled,
                first_attempt=current["attempts"], get_vars=team_vars, get_contact_vars=contact_vars,
                spawn_notice=spawn_notice,
                on_connected=lambda member: workflows.arm(sessions, conversation_id, mode, workflow),
                on_progress=on_progress, progress_names=progress_mode == "names", progress_id=current["handoffs"],
                announce=True)
            # Las teclas de quien llama durante la derivacion, con el tramo si esta hablando con la persona.
            line.on_dtmf = lambda digit: keys.press(digit, leg=tr.leg)
            await line.start()
            outcome = await tr.run(area_name, announced=announced)
            logger.info("llamada %s: derivacion a %r %s (%s)", conversation_id, area_name, outcome.status,
                        outcome.ended or outcome.result)
            # run() vuelve con el mensaje de vuelta ya sonado (_back espera el playout). Si quien llamó
            # cortó o la llamada se está cerrando (on_person_hangup=end), no hay a quién esperar.
            resumed = outcome.ended != "customer_hung_up"
        except transfer.CustomerGone:
            logger.info("llamada %s: el cliente corto durante la derivacion", conversation_id)
        except Exception:
            # Que el cliente no quede en silencio ni el tramo abierto (ocupa un canal).
            logger.exception("llamada %s: fallo la derivacion a %r", conversation_id, area_name)
            if tr is not None:
                tr.close()
            try:
                if (line := current["line"]) is not None:
                    await line.hold(False)
                    await line.resume()
                text = handoff_service.render(handoff_service.DEFAULT_MESSAGES["no_answer"], area=area_name)
                add_message("assistant", text)
                session.input.set_audio_enabled(True)
                await session.say(text, add_to_chat_ctx=False).wait_for_playout()
                if attention is not None:
                    attention.arm()   # derivación fallida y avisada: la ventana arranca de nuevo
            except Exception:
                logger.exception("llamada %s: no se pudo volver de la derivacion", conversation_id)
        finally:
            # La RoomLine sigue registrada despues de derivar: fuera de la derivacion sus teclas no se guardan.
            if current["line"] is not None:
                current["line"].on_dtmf = None
            session.input.set_audio_enabled(True)
            if tr is not None:
                current["attempts"] = tr.attempt
            current["transfer"] = None
            # El turno de la derivacion no se deshace aunque el cliente hable encima (settle_last_reply).
            agent.last_reply = None
        if attention is not None and resumed and not ending["reason"]:
            attention.arm()   # vuelve el agente y la persona no habla: avisos y corte según turn_attention

    # Watchdog de silencio (turn_attention; app/voice/attention.py): avisos y cierre si la persona
    # no responde. Con la función apagada (o loadtest) no se crea y nada cambia.
    if attention_cfg is not None and attention_cfg.enabled:
        def say_attention(text: str, *, allow_interruptions: bool):
            # Aviso del watchdog: fuera del contexto del LLM (como el de cuota) y sin grabación (el
            # tee del agente pisaría el audio del turno pendiente; docs/features/ATENCION_TURNO.md).
            agent._rec_suspend += 1
            try:
                handle = session.say(text, allow_interruptions=allow_interruptions, add_to_chat_ctx=False)
            except Exception:
                agent._rec_suspend -= 1
                raise
            handle.add_done_callback(lambda _: setattr(agent, "_rec_suspend", agent._rec_suspend - 1))
            return handle

        def transfer_no_response(area_id: str):
            # on_end=transfer: resolver el área por id (vacía = la primera); si no está (la borraron,
            # el agente quedó sin handoff), corta como siempre.
            st = engine.store.get(conversation_id)
            areas = st.progress.handoff_areas if st is not None else []
            name = (next((a["name"] for a in areas if a["id"] == area_id), None) if area_id
                    else (areas[0]["name"] if areas else None))
            return hang_up("no_response") if name is None else run_transfer(name, announced=True)

        def last_question() -> str:
            # La última respuesta real del agente (las piernas y avisos de derivación se guardan como
            # assistant y no cuentan); si no hay, el saludo.
            st = engine.store.get(conversation_id)
            messages = st.messages if st is not None else []
            for m in reversed(messages):
                if m.role == "assistant" and m.person is None and m.handoff_leg is None and m.text.strip():
                    return m.text
            return messages[0].text if messages else ""

        def second_text() -> str:
            # Con áreas se ofrece pasar con una persona; sin ellas, que repita lo que necesita.
            st = engine.store.get(conversation_id)
            return (settings.voice_no_response_second if st is not None and st.progress.handoff_areas
                    else settings.voice_no_response_second_no_areas)

        def attention_busy() -> bool:
            return (agent.turn_lock.locked() or current["transfer"] is not None or bool(ending["reason"])
                    or session.current_speech is not None)

        attention = AttentionWatchdog(attention_cfg, say_attention, lambda: hang_up("no_response"),
                                      transfer_no_response, attention_busy, sleep=ATTENTION_SLEEP,
                                      question=last_question, second=second_text)
        if attention_cfg.stt_retry:
            # VAD con voz y sin transcripción dentro del timeout (build_session): pedir que repita.
            session.on("user_transcription_timeout",
                       lambda ev: asyncio.create_task(attention.on_transcription_timeout()))

    agent = WorkflowAgent(engine, conversation_id, latency, on_completed=on_completed, record_dir=record_dir,
                          on_handoff=(lambda area, announced: asyncio.create_task(run_transfer(area, announced)))
                          if areas else None,
                          attention=attention)
    # Teclas de quien llama al agente (app/voice/dtmf.py): un turno del usuario por grupo. Mudo durante la derivacion
    # (las guarda la linea, keys) y al cortar. La entrante al equipo termina antes de que arranque la sesion.
    agent_keys = dtmf.AgentKeys(
        customer=customer_identity, on_digit=lambda digit: dtmf.record(sessions, state.client_id, conversation_id, digit),
        on_group=agent.reply_keys,
        active=lambda: current["transfer"] is None and not ending["reason"] and bool(state.client_id))

    def on_participant_left(p) -> None:
        if p.identity.startswith(transfer.PERSON_PREFIX):
            return   # una persona de una derivacion: lo maneja app/voice/handoff.py
        if p.identity.startswith(direct_calls.USER_PREFIX):
            return   # un usuario del panel de la entrante al equipo (entro tarde y se lo saco): no es el cliente
        if ending["reason"]:
            return   # el agente ya esta cortando: la room se cierra y esta salida no es del cliente
        end.mark()
        ending["reason"] = "customer_hangup"
        try:
            if current["transfer"] is not None:
                ctx.delete_room()   # que no quede la persona sola en la room; en 1.8 ya devuelve el Task
        finally:
            ctx.shutdown(reason="customer_hangup")

    ctx.room.on("participant_disconnected", on_participant_left)
    # Cortada desde la API (call_service.hang_up borra la room sin la salida del cliente) o se cerro la room.
    ctx.room.on("disconnected", lambda *_: end.mark())

    # WhatsApp por QR: el puente entra a la room despues del despacho; sin el, el pre-call vería la room vacia
    # (gone_during_pre_call) y el saludo sonaria al vacio. Si no llega, la room vence sin minutos.
    if wa_qr:
        join_timeout = metadata.get("join_timeout_seconds") or settings.wa_qr_call_join_seconds
        try:
            await asyncio.wait_for(ctx.wait_for_participant(), timeout=join_timeout)
        except asyncio.TimeoutError:
            fail(f"El puente de WhatsApp no entró a la room ({join_timeout} s)", "wa_join_timeout")
            return

    # Campaña de voz: si lo primero que dice quien atiende suena a buzon, el intento queda `voicemail`
    # (se reintenta segun la campaña) y se corta (app/campaigns/voicemail.py).
    voicemail = VoicemailDetector() if metadata.get("campaign_contact_id") else None

    async def voicemail_hang_up():
        logger.info("llamada %s: atendio un contestador, se corta", conversation_id)
        with sessions() as s:
            campaign_calls.close_attempt(s, conversation_id, "voicemail",
                                         error={"message": "Atendió un contestador", "reason": "voicemail"})
            s.commit()
        session.interrupt()
        await hang_up("voicemail")

    def on_transcript(ev) -> None:
        if attention is not None and ev.is_final and ev.transcript.strip():
            attention.reset()   # texto real de la persona: ventana nueva (docs/features/ATENCION_TURNO.md)
        if voicemail is not None and voicemail.feed(ev.transcript, ev.is_final):
            asyncio.create_task(voicemail_hang_up())

    session.on("user_input_transcribed", on_transcript)

    def gone_during_pre_call() -> bool:
        """Mientras esperaba: corto el cliente (sale por on_participant_left o, en una entrante, ya no esta), o la
        cortaron desde la API, que borra la room sin esa salida (call_service.hang_up)."""
        if ending["reason"] or not ctx.room.isconnected() or (mode == CallMode.entrante and customer_identity() is None):
            return True
        with sessions() as s:
            call = s.get(CallRow, conversation_id)
            return call is None or bool(call.ended_reason)

    # Pre-call, con finalize y la salida del cliente ya registrados. Antes de todo lo que la persona oye y de marcar.
    if workflow.workflows and workflow.workflows.pre_call and mode != CallMode.loadtest:
        if (rendered := await engine.run_pre_call(conversation_id)) is not None:
            opening = rendered
        if gone_during_pre_call():
            logger.info("llamada %s: termino durante el pre-call", conversation_id)
            started_at = team_started
            end.mark()
            if not ending["reason"]:
                ending["reason"] = "customer_hangup"
                ctx.shutdown(reason="customer_hangup")
            return

    await session.start(agent=agent, room=ctx.room)
    ctx.room.on("sip_dtmf_received", agent_keys.on_dtmf)

    # La room queda en la llamada: con ella se corta desde la API (call_service.hang_up).
    if team_started is None:
        update_call(status=CallStatus.sonando, room=ctx.room.name)
    if phone:
        max_duration = metadata.get("max_duration_seconds") or settings.call_max_duration_seconds
        try:
            await ctx.api.sip.create_sip_participant(
                api.CreateSIPParticipantRequest(
                    room_name=ctx.room.name,
                    sip_trunk_id=await outbound_trunk_id(ctx.api),
                    sip_call_to=phone,
                    # Caller ID: el numero del cliente. Asterisk hoy lo pisa con ANURA_DID
                    # (docs/TELEFONIA_ANURA.md).
                    sip_number=metadata.get("from_number") or "",
                    participant_identity="customer",
                    participant_name="Cliente",
                    wait_until_answered=True,
                    ringing_timeout=Duration(seconds=settings.call_ringing_timeout_seconds),
                    max_call_duration=Duration(seconds=max_duration),
                    headers=full_call_headers(metadata, conversation_id),
                )
            )
        except Exception as e:
            result, sip_code = campaign_calls.classify_error(e)
            logger.exception("sip call failed %s (%s, SIP %s)", conversation_id, result, sip_code)
            # Que no atendio o estaba ocupado queda como motivo de la llamada (la UI la marca "No atendida");
            # el resto de los fallos de la saliente, como sip_call_failed, con el error de LiveKit.
            reason = result if result in campaign_calls.RESULT_MESSAGES else "sip_call_failed"
            fail(campaign_calls.RESULT_MESSAGES.get(result, str(e)), reason, result, sip_code)
            return
    elif mode in (CallMode.prueba, CallMode.loadtest, CallMode.web):
        join_timeout = metadata.get("join_timeout_seconds") or 300
        try:
            await asyncio.wait_for(ctx.wait_for_participant(), timeout=join_timeout)
        except asyncio.TimeoutError:
            fail(f"Nadie se conecto a la room de prueba ({join_timeout} s)", "test_mode_timeout")
            return

    if team_started is not None:
        started_at = team_started     # ya en curso desde que entro al equipo
    else:
        started_at = time.time()
        update_call(status=CallStatus.en_curso, started_at=utcnow())
    workflows.arm(sessions, conversation_id, mode, workflow, only_when="always")
    analysis.arm(sessions, conversation_id, workflow)
    if mode in quota.MINUTE_MODES:
        watchdogs.append(asyncio.create_task(quota_watchdog()))
    if not phone and metadata.get("max_duration_seconds"):
        # La de prueba y la del link (web, que ademas tiene el corte por minutos del tier).
        watchdogs.append(asyncio.create_task(duration_limit(metadata["max_duration_seconds"])))
    # Pausa antes de hablar (first_message_delay_ms): sin ella el saludo arranca apenas
    # se conecta el audio y se puede perder el principio.
    if delay_ms := workflow.first_message_delay_ms:
        await asyncio.sleep(delay_ms / 1000)
    if workflow.record_audio and workflow.recording_notice:
        await session.say(RECORDING_NOTICE, add_to_chat_ctx=False)
    # Apertura pregenerada al guardar el agente (opening_audio), si coincide version, voz y texto.
    if (pcm := opening_audio.load_pcm(state.agent_id, workflow, voice, opening)) is not None:
        logger.info("llamada %s: apertura pregenerada (%.1f s)", conversation_id,
                    len(pcm) / (2 * opening_audio.SAMPLE_RATE))
        opening_say = session.say(opening, audio=agent.opening_frames(pcm))
    else:
        opening_say = session.say(opening)
    # La ventana de silencio arranca cuando la apertura termina de sonar (docs/features/ATENCION_TURNO.md).
    if attention is not None:
        opening_say.add_done_callback(lambda _: attention.arm())
    await opening_say


def worker_options() -> WorkerOptions:
    return WorkerOptions(
        entrypoint_fnc=entrypoint,
        agent_name=settings.livekit_agent_name,
        ws_url=settings.livekit_url,
        api_key=settings.livekit_api_key,
        api_secret=settings.livekit_api_secret,
        shutdown_process_timeout=SHUTDOWN_PROCESS_TIMEOUT,
    )


if __name__ == "__main__":
    cli.run_app(worker_options())
