"""API de inferencia: LLM, STT y TTS propios detras de una API key del cliente.

Compatible con la API de OpenAI (`/chat/completions`, `/audio/transcriptions`, `/audio/speech`):
sirve el SDK de OpenAI apuntado a `/api/v1/inference`. La app autentica la key, aplica los limites
del tier (services/api_usage.py), reenvia al motor con la clave interna (VLLM_API_KEY) y suma lo
consumido: tokens que informa el LLM, y segundos de audio que informa el STT o que miden los bytes
del TTS. Los agentes integrados (llamadas, WhatsApp) no pasan por aca.

Cada pedido usa su propio cliente HTTP y su propia sesion de base (el consumo se registra al
terminar, tambien en un stream que el cliente corta); en los tests se inyecta un transporte falso.
Ademas del agregado diario, cada pedido queda en `api_requests` (services/api_requests.py) con su
estado, duracion y consumo, tambien los que fallan.
"""
import base64
import json
import logging
import struct
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from functools import cache

import anyio
import httpx
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from starlette.background import BackgroundTask
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..db import get_sessionmaker
from ..llm.catalog import get_catalog
from ..llm.spec import TEMPLATE, ModelSpec
from . import api_content, api_requests, api_usage, tts, voices
from .errors import Invalid, ServiceError, Upstream

logger = logging.getLogger(__name__)

CHARS_PER_TOKEN = 3        # estimacion cuando el motor no informa el uso (stream cortado)
WAV_HEADER_BYTES = 44
PCM_SAMPLE_RATE = 24_000   # Qwen3-TTS: 24 kHz, mono, 16 bits
TTS_FORMATS = ("wav", "pcm")
TTS_STREAM_FORMATS = ("audio", "sse")
PCM_BYTES_PER_SECOND = PCM_SAMPLE_RATE * 2
STT_FORMATS = ("json", "text", "verbose_json")
# Lo unico que se reenvia al LLM: el resto (guided_*, chat_template_kwargs, logprobs...) lo fija
# la plataforma o no se admite.
CHAT_PARAMS = ("messages", "temperature", "top_p", "stop", "seed", "presence_penalty", "frequency_penalty",
               "response_format", "tools", "tool_choice")


def _message(text: str) -> str:
    """El mensaje de error de un motor ({"error": {"message"}}, {"detail"} o texto plano)."""
    try:
        body = json.loads(text)
    except ValueError:
        return text.strip()[:300]
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:300]
        if body.get("detail"):
            return str(body["detail"])[:300]
    return text.strip()[:300]


def _upstream_error(engine: str, status: int, text: str) -> ServiceError:
    """El motor rechazo el pedido. Un 4xx de pedido invalido (texto largo, formato) vuelve como 400
    con su mensaje; lo demas (caido, nuestra clave interna, saturado) es 502 sin detalles."""
    if status in (400, 404, 413, 422):
        return ServiceError(f"El motor {engine} rechazó el pedido: {_message(text)}", "upstream_rejected")
    logger.warning("inferencia %s: el motor respondio %s: %s", engine, status, text[:300])
    return Upstream(f"El motor {engine} no está disponible ({status})", "upstream_error")


def _sse(event: dict) -> bytes:
    return f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n".encode()


def _positive_int(value, name: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise Invalid(f"{name} tiene que ser un entero positivo", "invalid_request")
    return value


@dataclass
class Trace:
    """Lo que se anota de un pedido en api_requests, ademas del consumo."""
    kind: str
    stream: bool = False
    voice: str | None = None
    response_format: str | None = None
    characters: int | None = None
    started: float = field(default_factory=time.monotonic)
    first_byte: float | None = None
    # Archivos del pedido que se guardan (services/api_content.py); None si el cliente no guarda contenido.
    content: dict[str, bytes] | None = None

    def mark(self) -> None:
        if self.first_byte is None:
            self.first_byte = time.monotonic()

    def fields(self) -> dict:
        now = time.monotonic()
        return {"stream": self.stream, "voice": self.voice, "response_format": self.response_format,
                "characters": self.characters, "duration_ms": int((now - self.started) * 1000),
                "ttfb_ms": None if self.first_byte is None else int((self.first_byte - self.started) * 1000)}


class _Internal(ServiceError):
    """Solo para anotar un error inesperado (500) en api_requests."""
    status_code = 500
    default_code = "internal_error"


# Consumo del agregado diario -> columnas de api_requests.
_LOG_FIELDS = {"llm_input_tokens": "input_tokens", "llm_output_tokens": "output_tokens",
               "stt_seconds": "audio_seconds", "tts_seconds": "audio_seconds"}


class InferenceGateway:
    def __init__(self, sessions: sessionmaker[Session], transport: httpx.AsyncBaseTransport | None = None):
        self.sessions = sessions
        self.transport = transport

    # ---------- comun ----------

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=httpx.Timeout(settings.inference_timeout_seconds, connect=5),
                                 transport=self.transport)

    @staticmethod
    def _headers() -> dict[str, str]:
        return {"Authorization": f"Bearer {settings.vllm_api_key}"}

    @staticmethod
    def _capture(access, trace: Trace, files: dict[str, bytes]) -> None:
        """Prende la captura del contenido si el cliente la tiene y hay disco."""
        if getattr(access.client, "store_api_content", False) and api_content.has_room():
            trace.content = files

    def _save_sync(self, access, row, files: dict[str, bytes]) -> None:
        if row is not None and files:
            api_content.save(self.sessions, row[0], access.client.id, row[1], files)

    async def _save(self, access, row, files: dict[str, bytes] | None) -> None:
        """Guarda el contenido despues de anotar la fila (ya salio el ultimo byte); una falla no se propaga."""
        if not files:
            return
        with anyio.CancelScope(shield=True):
            try:
                await anyio.to_thread.run_sync(lambda: self._save_sync(access, row, files))
            except Exception:
                logger.exception("no se pudo guardar el contenido de la API de %s", access.client.slug)

    def _later(self, access, row, files: dict[str, bytes] | None) -> BackgroundTask | None:
        """Sin stream: el contenido se escribe despues de responder, para no sumar el disco a la latencia."""
        return BackgroundTask(self._save_sync, access, row, files) if files else None

    def _record_sync(self, access, trace: Trace, status: str, error: ServiceError | None, deltas: dict):
        with self.sessions() as s:
            if deltas:
                api_usage.record(s, access.client.id, access.key.id, **deltas)
            usage = {col: deltas[k] for k, col in _LOG_FIELDS.items() if k in deltas}
            if usage.get("audio_seconds") is not None:
                usage["audio_seconds"] = round(usage["audio_seconds"], 3)
            return api_requests.log(s, access.client.id, access.key.id, trace.kind, status, **trace.fields(), **usage,
                             http_status=error.status_code if error else 200,
                             error_code=error.code if error else None)

    async def _record(self, access, trace: Trace, status: str = "ok", error: ServiceError | None = None,
                      **deltas):
        """Devuelve (id, created_at) de la fila, o None si no se pudo anotar."""
        # Blindado: en un stream que el cliente corta, la tarea se cancela y el consumo igual se anota.
        with anyio.CancelScope(shield=True):
            try:
                return await anyio.to_thread.run_sync(lambda: self._record_sync(access, trace, status, error, deltas))
            except Exception:
                logger.exception("no se pudo registrar el consumo de la API de %s", access.client.slug)
                return None

    async def _traced(self, access, trace: Trace, call):
        """Corre el pedido y, si falla antes de responder, lo anota como error (sin consumo)."""
        try:
            return await call
        except ServiceError as e:
            row = await self._record(access, trace, "error", e)
            if e.code == "upstream_rejected":   # llego al motor: se guarda lo pedido, sin respuesta
                await self._save(access, row, trace.content)
            raise
        except Exception:
            await self._record(access, trace, "error", _Internal("error interno"))
            raise

    # ---------- LLM ----------

    def _chat_request(self, body: dict, access, spec: ModelSpec) -> dict:
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages or not all(isinstance(m, dict) for m in messages):
            raise Invalid("messages tiene que ser una lista con al menos un mensaje", "invalid_request")
        if body.get("n") not in (None, 1):
            raise Invalid("Solo se admite n=1", "invalid_request")
        upstream = {k: body[k] for k in CHAT_PARAMS if body.get(k) is not None}
        cap = settings.inference_llm_max_tokens
        requested = _positive_int(body.get("max_completion_tokens"), "max_completion_tokens") \
            or _positive_int(body.get("max_tokens"), "max_tokens")
        max_tokens = min(requested or cap, cap)
        left = access.remaining.llm_output_tokens
        if left is not None:   # el pedido no puede generar mas de lo que le queda al cliente este mes
            max_tokens = max(min(max_tokens, left), 1)
        # El modelo default de la plataforma (app/llm/catalog.py); el del cliente se ignora.
        upstream |= {"model": spec.model, "max_tokens": max_tokens, "stream": bool(body.get("stream"))}
        if spec.dialect.reasoning == TEMPLATE:
            upstream["chat_template_kwargs"] = {"enable_thinking": bool(spec.defaults.get("enable_thinking"))}
        if upstream["stream"]:
            upstream["stream_options"] = {"include_usage": True}   # sin esto vLLM no informa los tokens
        return upstream

    @staticmethod
    def _prompt_estimate(messages: list[dict]) -> int:
        chars = sum(len(json.dumps(m.get("content", ""), ensure_ascii=False)) for m in messages)
        return chars // CHARS_PER_TOKEN + 1

    async def chat(self, access, body: dict):
        trace = Trace("llm", stream=bool(body.get("stream")))
        return await self._traced(access, trace, self._chat(access, body, trace))

    async def _chat(self, access, body: dict, trace: Trace):
        spec = get_catalog().default()
        upstream = self._chat_request(body, access, spec)
        self._capture(access, trace, {"request.json": _json(body)})
        server = spec.server
        url = f"{server.base_url}/chat/completions"
        headers = {"Authorization": f"Bearer {server.api_key}", **(server.headers or {})}
        http = self._http()
        try:
            if not upstream["stream"]:
                async with http:
                    r = await http.post(url, json=upstream, headers=headers)
                if r.status_code != 200:
                    raise _upstream_error("LLM", r.status_code, r.text)
                data = r.json()
                usage = data.get("usage") or {}
                row = await self._record(
                    access, trace, llm_requests=1,
                    llm_input_tokens=int(usage.get("prompt_tokens") or self._prompt_estimate(upstream["messages"])),
                    llm_output_tokens=int(usage.get("completion_tokens") or 0))
                files = trace.content and {**trace.content, "response.json": r.content}
                return JSONResponse(data, background=self._later(access, row, files))
            response = await http.send(http.build_request("POST", url, json=upstream, headers=headers),
                                       stream=True)
        except httpx.HTTPError as e:
            await http.aclose()
            raise Upstream(f"El motor LLM no responde: {type(e).__name__}", "upstream_error") from e
        except BaseException:
            await http.aclose()
            raise
        if response.status_code != 200:
            text = (await response.aread()).decode(errors="replace")
            await response.aclose()
            await http.aclose()
            raise _upstream_error("LLM", response.status_code, text)
        return StreamingResponse(self._chat_stream(access, trace, upstream, http, response),
                                 media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    async def _chat_stream(self, access, trace: Trace, upstream: dict, http: httpx.AsyncClient,
                           response: httpx.Response) -> AsyncIterator[bytes]:
        """Reenvia el SSE tal cual y lee el chunk final con `usage`. Si el stream se corta antes,
        estima: los tokens de salida como los chunks con contenido y los de entrada por caracteres."""
        usage: dict | None = None
        chunks = 0
        tail = b""
        completed = False
        message = _Message() if trace.content is not None else None
        try:
            async for data in response.aiter_bytes():
                trace.mark()
                # Se cuenta antes de entregar: si el cliente corta justo despues de este pedazo, ya cuenta.
                lines = (tail + data).split(b"\n")
                tail = lines.pop()
                for line in lines:
                    if not line.startswith(b"data:") or b"[DONE]" in line:
                        continue
                    if message is not None:
                        message.add(line[5:])
                    if b'"usage":{' in line or b'"usage": {' in line:
                        try:
                            found = json.loads(line[5:]).get("usage")
                        except ValueError:
                            found = None
                        usage = found or usage
                    elif b'"content"' in line:
                        chunks += 1
                yield data
            completed = True
        except httpx.HTTPError as e:
            logger.warning("inferencia LLM: stream cortado: %s", type(e).__name__)
        finally:
            await response.aclose()
            await http.aclose()
            usage = usage or {}
            row = await self._record(
                access, trace, "ok" if completed else "cut", llm_requests=1,
                llm_input_tokens=int(usage.get("prompt_tokens") or self._prompt_estimate(upstream["messages"])),
                llm_output_tokens=int(usage.get("completion_tokens") or chunks))
            if message is not None:
                await self._save(access, row, {**trace.content, "response.json": _json(message.result())})

    # ---------- STT ----------

    async def transcribe(self, access, audio: bytes, filename: str | None, content_type: str | None,
                         language: str | None, response_format: str):
        trace = Trace("stt", response_format=response_format[:16])
        return await self._traced(access, trace, self._transcribe(audio, filename, content_type, language,
                                                                  response_format, access, trace))

    async def _transcribe(self, audio: bytes, filename: str | None, content_type: str | None,
                          language: str | None, response_format: str, access, trace: Trace):
        limit = settings.inference_stt_max_bytes
        if len(audio) > limit:
            raise ServiceError(f"El audio supera los {limit // (1024 * 1024)} MB", "payload_too_large")
        if response_format not in STT_FORMATS:
            raise Invalid(f"response_format no soportado: {response_format} (usá {', '.join(STT_FORMATS)})",
                          "invalid_request")
        if not audio:
            raise Invalid("El archivo de audio está vacío", "invalid_request")
        self._capture(access, trace, {api_content.input_name(filename): audio})
        form = {"model": settings.vllm_stt_model, "response_format": "verbose_json"}   # verbose: trae la duracion
        if language:
            form["language"] = language
        files = {"file": (filename or "audio", audio, content_type or "application/octet-stream")}
        try:
            async with self._http() as http:
                r = await http.post(f"{settings.vllm_stt_base_url}/audio/transcriptions", data=form, files=files,
                                    headers=self._headers())
        except httpx.HTTPError as e:
            raise Upstream(f"El motor STT no responde: {type(e).__name__}", "upstream_error") from e
        if r.status_code != 200:
            raise _upstream_error("STT", r.status_code, r.text)
        result = r.json()
        seconds = float(result.get("duration") or 0)
        row = await self._record(access, trace, stt_requests=1, stt_seconds=seconds)
        later = self._later(access, row, trace.content and {**trace.content, "response.json": r.content})
        text = result.get("text", "")
        if response_format == "text":
            return PlainTextResponse(text, background=later)
        if response_format == "verbose_json":
            return JSONResponse({**result, "language": result.get("language") or language, "duration": seconds},
                                background=later)
        return JSONResponse({"text": text, "usage": {"type": "duration", "seconds": round(seconds, 3)}},
                            background=later)

    # ---------- TTS ----------

    async def speech(self, access, voice: str, text: str, response_format: str | None, stream_format: str = "audio"):
        """response_format: `wav` (archivo completo, con encabezado correcto) o `pcm` (24 kHz, mono, 16 bits, a
        medida que se sintetiza). stream_format: `audio` (los bytes) o `sse` (eventos de OpenAI, solo con pcm)."""
        trace = Trace("tts", stream=(response_format or ("pcm" if stream_format == "sse" else "wav")) == "pcm",
                      voice=voice.strip().lower()[:64], response_format=(response_format or "")[:16] or None,
                      characters=len(text.strip()))
        return await self._traced(access, trace, self._speech(access, voice, text, response_format, stream_format,
                                                              trace))

    async def _speech(self, access, voice: str, text: str, response_format: str | None, stream_format: str,
                      trace: Trace):
        voice = voice.strip().lower()
        # Una voz que el checkpoint no tiene mata el engine de vllm-tts (AGENTS.md): solo las del catalogo.
        if voice not in voices.catalog():
            raise Invalid(f"Voz inexistente: {voice}. Las disponibles están en GET /api/v1/inference/voices",
                          "invalid_voice")
        text = text.strip()
        if not text:
            raise Invalid("input vacío", "invalid_request")
        if len(text) > settings.inference_tts_max_chars:
            raise Invalid(f"input de más de {settings.inference_tts_max_chars} caracteres: partilo en pedidos más "
                          "cortos", "invalid_request")
        if stream_format not in TTS_STREAM_FORMATS:
            raise Invalid(f"stream_format no soportado: {stream_format} (usá {', '.join(TTS_STREAM_FORMATS)})",
                          "invalid_request")
        response_format = response_format or ("pcm" if stream_format == "sse" else "wav")
        if response_format not in TTS_FORMATS:
            raise Invalid(f"response_format no soportado: {response_format} (usá {', '.join(TTS_FORMATS)})",
                          "invalid_request")
        if stream_format == "sse" and response_format != "pcm":
            raise Invalid("stream_format=sse solo se usa con response_format=pcm", "invalid_request")
        trace.response_format = response_format if stream_format == "audio" else f"{response_format}+sse"
        # pcm: el motor transmite el audio de a pedazos (SSE) y se reenvia al instante. wav: el archivo entero.
        incremental = response_format == "pcm"
        self._capture(access, trace, {"request.json": _json({"input": text, "voice": voice,
                                                             "response_format": response_format,
                                                             "stream_format": stream_format})})
        body = {"model": settings.vllm_tts_model, "voice": voice, "input": text, "response_format": response_format}
        if incremental:
            body["stream"] = True
        http = self._http()
        try:
            response = await http.send(
                http.build_request("POST", f"{settings.vllm_tts_base_url}/audio/speech", json=body,
                                   headers=self._headers()), stream=True)
        except httpx.HTTPError as e:
            await http.aclose()
            raise Upstream(f"El motor TTS no responde: {type(e).__name__}", "upstream_error") from e
        if response.status_code != 200:
            detail = (await response.aread()).decode(errors="replace")
            await response.aclose()
            await http.aclose()
            raise _upstream_error("TTS", response.status_code, detail)
        if not incremental:
            return StreamingResponse(self._speech_file(access, trace, http, response), media_type="audio/wav",
                                     headers={"Cache-Control": "no-store"})
        headers = {"Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        media = "text/event-stream" if stream_format == "sse" else "audio/pcm"
        return StreamingResponse(self._speech_pcm(access, trace, stream_format, http, response), media_type=media,
                                 headers=headers)

    async def _speech_file(self, access, trace: Trace, http: httpx.AsyncClient,
                           response: httpx.Response) -> AsyncIterator[bytes]:
        """WAV completo: se reenvia tal cual y los segundos salen del encabezado y los bytes."""
        header = b""
        total = 0
        completed = False
        audio = _Audio() if trace.content is not None else None
        try:
            async for data in response.aiter_bytes():
                trace.mark()
                if len(header) < WAV_HEADER_BYTES:
                    header += data[:WAV_HEADER_BYTES - len(header)]
                total += len(data)
                if audio is not None:
                    audio.add(data)
                yield data
            completed = True
        except httpx.HTTPError as e:
            logger.warning("inferencia TTS: stream cortado: %s", type(e).__name__)
        finally:
            await response.aclose()
            await http.aclose()
            row = await self._record(access, trace, "ok" if completed else "cut", tts_requests=1,
                                     tts_seconds=audio_seconds("wav", header, total))
            if audio is not None:
                await self._save(access, row, audio.files(trace.content, wav=True))

    async def _speech_pcm(self, access, trace: Trace, stream_format: str, http: httpx.AsyncClient,
                          response: httpx.Response) -> AsyncIterator[bytes]:
        """PCM a medida que el motor lo sintetiza. `audio`: los bytes crudos. `sse`: los eventos
        `speech.audio.delta` (audio en base64) y un `speech.audio.done` final con el uso y la duracion.
        Se cuenta el audio que salio: si el cliente corta, se cobra lo ya entregado."""
        total = 0
        done = False
        completed = False
        audio = _Audio() if trace.content is not None else None
        try:
            async for event in tts.sse_events(response):
                kind = event.get("type")
                if kind == "speech.audio.delta" and event.get("audio"):
                    trace.mark()
                    pcm = base64.b64decode(event["audio"])
                    total += len(pcm)
                    if audio is not None:
                        audio.add(pcm)
                    yield pcm if stream_format == "audio" else _sse({"type": kind, "audio": event["audio"]})
                elif kind == "speech.audio.done":
                    done = True
                    if stream_format == "sse":
                        yield _sse({"type": kind, "usage": event.get("usage"),
                                    "duration_seconds": round(total / PCM_BYTES_PER_SECOND, 3)})
            if stream_format == "sse" and not done:   # el motor cerro sin `done`: se avisa igual el fin
                yield _sse({"type": "speech.audio.done", "usage": None,
                            "duration_seconds": round(total / PCM_BYTES_PER_SECOND, 3)})
            completed = True
        except httpx.HTTPError as e:
            logger.warning("inferencia TTS: stream cortado: %s", type(e).__name__)
        finally:
            await response.aclose()
            await http.aclose()
            row = await self._record(access, trace, "ok" if completed else "cut", tts_requests=1,
                                     tts_seconds=total / PCM_BYTES_PER_SECOND)
            if audio is not None:
                await self._save(access, row, audio.files(trace.content, wav=False))

    # ---------- catalogo ----------

    @staticmethod
    def models() -> list[dict]:
        return [{"id": get_catalog().default().model, "object": "model", "owned_by": "atentina", "engine": "llm"},
                {"id": settings.vllm_stt_model, "object": "model", "owned_by": "atentina", "engine": "stt"},
                {"id": settings.vllm_tts_model, "object": "model", "owned_by": "atentina", "engine": "tts"}]


def _json(data) -> bytes:
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


class _Message:
    """El mensaje de un stream del LLM rearmado de sus chunks (protocolo de OpenAI): contenido, razonamiento,
    tool_calls unidas por `index`, finish_reason y usage."""
    def __init__(self):
        self.content, self.reasoning, self.finish, self.usage = [], [], None, None
        self.calls: dict[int, dict] = {}

    def add(self, line: bytes) -> None:
        try:
            chunk = json.loads(line)
        except ValueError:
            return
        if not isinstance(chunk, dict):
            return
        self.usage = chunk.get("usage") or self.usage
        for choice in chunk.get("choices") or []:
            if not isinstance(choice, dict):
                continue
            self.finish = choice.get("finish_reason") or self.finish
            delta = choice.get("delta") or {}
            if not isinstance(delta, dict):
                continue
            if isinstance(delta.get("content"), str):
                self.content.append(delta["content"])
            reasoning = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(reasoning, str):
                self.reasoning.append(reasoning)
            for call in delta.get("tool_calls") or []:
                if not isinstance(call, dict):
                    continue
                into = self.calls.setdefault(call.get("index", 0), {"id": None, "type": "function",
                                                                     "function": {"name": "", "arguments": ""}})
                into["id"] = call.get("id") or into["id"]
                into["type"] = call.get("type") or into["type"]
                fn = call.get("function") or {}
                into["function"]["name"] += fn.get("name") or ""
                into["function"]["arguments"] += fn.get("arguments") or ""

    def result(self) -> dict:
        message: dict = {"role": "assistant", "content": "".join(self.content)}
        if self.reasoning:
            message["reasoning_content"] = "".join(self.reasoning)
        if self.calls:
            message["tool_calls"] = [self.calls[i] for i in sorted(self.calls)]
        return {"message": message, "finish_reason": self.finish, "usage": self.usage}


class _Audio:
    """El audio de un TTS que se guarda, hasta API_CONTENT_MAX_AUDIO_BYTES."""
    def __init__(self):
        self.parts: list[bytes] = []
        self.size = 0
        self.truncated = False

    def add(self, data: bytes) -> None:
        room = settings.api_content_max_audio_bytes - self.size
        if len(data) > room:
            data, self.truncated = data[:max(room, 0)], True
        if data:
            self.parts.append(data)
            self.size += len(data)

    def files(self, request: dict[str, bytes], wav: bool) -> dict[str, bytes]:
        audio = b"".join(self.parts)
        files = dict(request)
        if self.truncated:
            files["request.json"] = _json({**json.loads(request["request.json"]), "truncated": True})
        if audio:
            files["output.wav"] = audio if wav else api_content.pcm_to_wav(audio)
        return files


def audio_seconds(response_format: str, header: bytes, total_bytes: int) -> float:
    """Duracion del audio que salio: WAV (44 bytes de encabezado, con su frecuencia, canales y bits) o
    PCM crudo (24 kHz, mono, 16 bits)."""
    rate, channels, bits, body = PCM_SAMPLE_RATE, 1, 16, total_bytes
    if response_format == "wav" and len(header) >= WAV_HEADER_BYTES and header[:4] == b"RIFF":
        channels, rate, _, _, bits = struct.unpack("<HIIHH", header[22:36])
        body = max(total_bytes - WAV_HEADER_BYTES, 0)
    per_second = rate * channels * (bits // 8)
    return body / per_second if per_second else 0.0


@cache
def get_gateway() -> InferenceGateway:
    return InferenceGateway(get_sessionmaker())
