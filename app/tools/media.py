"""Imagenes y videos que devuelven las herramientas (docs/features/HERRAMIENTAS.md).

El resultado de una herramienta con `media` se procesa antes de `finish`: se extraen hasta `max` referencias,
se borra la clave `url` de cada item de una copia de los datos (ninguna URL llega al modelo ni a la traza) y,
si el canal tiene sumidero y muestra medios, se descargan en paralelo (10 s en total), se validan en un hilo
(Pillow para imagenes, PyAV para video) y se guardan por el sumidero. Los motivos y estados son fijos: nunca
se reescribe texto de la respuesta ajena.
"""
import asyncio
import copy
import hashlib
import io
import json
import logging
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode, urlparse, urlunparse

from . import runtime
from .schema import CodeTool, HttpTool

logger = logging.getLogger(__name__)

MAX_MEDIA_BYTES = 16 * 1024 * 1024
DOWNLOAD_TIMEOUT_S = 10.0
IMAGE_MAX_BYTES = 5 * 1024 * 1024
IMAGE_MAX_PIXELS = 40_000_000
IMAGE_MAX_SIDE = 1600
VIDEO_MAX_BYTES = 16 * 1024 * 1024
# Solo el demuxer de la familia mp4 (docs/features/HERRAMIENTAS.md, "media").
MP4_DEMUXERS = "mov,mp4,m4a,3gp,3g2,mj2"

IMAGE = "image"
VIDEO = "video"
LABEL_IMAGE = "imagen"
LABEL_VIDEO = "video"

STATE_SENT = "se envía con tu respuesta"
STATE_CHANNEL = "este canal no muestra imágenes ni videos"

REASON_TIMEOUT = "no respondió a tiempo"
REASON_REDIRECT = "redirección"
REASON_BLOCKED = "dirección no permitida"
REASON_TOO_LARGE = "pasa el tamaño máximo"
REASON_INVALID = "no es una imagen ni un video válido"
REASON_NO_SPACE = "sin espacio"
REASON_PLAN = "el plan no incluye imágenes ni videos"
REASON_LIMIT = "tope de 5 por respuesta"


def http_reason(status: int) -> str:
    return f"HTTP {status}"


# Los motivos fijos de "no se pudo obtener: <motivo>"; en protocolo se muestra "HTTP <n>".
REASONS = (REASON_TIMEOUT, "HTTP <n>", REASON_REDIRECT, REASON_BLOCKED, REASON_TOO_LARGE,
           REASON_INVALID, REASON_NO_SPACE, REASON_PLAN, REASON_LIMIT)


def failed(reason: str) -> str:
    return f"no se pudo obtener: {reason}"


@dataclass(frozen=True)
class MediaRef:
    """Una referencia extraida del resultado. La URL vive solo en memoria (repr=False) y no se guarda ni se loguea."""
    url: str = field(repr=False)
    host: str
    tipo: str | None = None          # image/video si el item lo declara; None: decide el contenido
    tipo_invalido: bool = False
    caption: str = ""

    def descripcion(self) -> str:
        return runtime.clip(self.caption, 200) if self.caption else ""


@dataclass
class MediaItem:
    """Un medio ya resuelto: valido (con bytes normalizados) o rechazado con motivo fijo."""
    tipo: str | None = None          # image/video validado o declarado
    tipo_declarado: str | None = None
    descripcion: str = ""
    caption: str = ""
    host: str = ""
    data: bytes | None = field(default=None, repr=False)
    mime: str | None = None
    ext: str | None = None
    sha256: str | None = None
    width: int | None = None
    height: int | None = None
    duration_ms: int | None = None
    reason: str | None = None

    @property
    def label(self) -> str:
        kind = self.tipo or self.tipo_declarado
        return LABEL_IMAGE if kind == IMAGE else LABEL_VIDEO if kind == VIDEO else LABEL_IMAGE

    @property
    def size(self) -> int | None:
        return len(self.data) if self.data is not None else None


class MediaSink(Protocol):
    """Lo que un canal (o la prueba) hace con los medios de un turno."""
    shows: bool

    def admit(self, n: int) -> tuple[int, str | None]:
        """(cuantos se pueden atender, motivo fijo | None) antes de descargar: tope del turno, plan, cuota y disco."""
        ...

    async def save(self, spec: runtime.ToolSpec, item: MediaItem) -> str:
        """Guarda un medio (o registra el rechazo con `item.reason`) y devuelve el estado para el modelo."""
        ...


class TrialSink:
    """Sumidero de la prueba de una herramienta: descarga y valida; no guarda ni cuenta cuota."""
    shows = True

    def admit(self, n: int) -> tuple[int, str | None]:
        return n, None

    async def save(self, spec: runtime.ToolSpec, item: MediaItem) -> str:
        return failed(item.reason) if item.reason else STATE_SENT


# ---------- extraccion ----------

def extract(spec: runtime.ToolSpec, result: runtime.ToolResult) -> list[MediaRef]:
    """Copia result.data sin las URLs de los items y devuelve hasta `max` referencias."""
    cfg = spec.tool.media
    if cfg is None or not result.ok:
        return []
    data = copy.deepcopy(result.data)
    result.data = data
    raw = runtime.get_path(data, cfg.items)
    items = raw if isinstance(raw, list) else [raw] if isinstance(raw, dict) else []
    refs: list[MediaRef] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        url = runtime.get_path(item, cfg.url)
        runtime._drop_path(item, cfg.url)
        if not isinstance(url, str) or not url.strip() or len(refs) >= cfg.max:
            continue
        caption_value = runtime.get_path(item, cfg.caption) if cfg.caption else None
        caption = caption_value[:1024] if isinstance(caption_value, str) else ""
        tipo_value = runtime.get_path(item, cfg.type) if cfg.type else None
        tipo: str | None = None
        tipo_invalido = False
        if tipo_value is not None and str(tipo_value).strip():
            raw_type = str(tipo_value).strip().lower()
            if raw_type in ("image", "imagen"):
                tipo = IMAGE
            elif raw_type == "video":
                tipo = VIDEO
            else:
                tipo_invalido = True
        url = url.strip()
        try:
            host = (urlparse(url).hostname or "").lower()[:255]
        except ValueError:
            host = ""
        refs.append(MediaRef(url=url, host=host, tipo=tipo, tipo_invalido=tipo_invalido, caption=caption))
    return refs


# ---------- red / origen ----------

def _origin(parts) -> tuple[str, str, int] | None:
    scheme = (parts.scheme or "").lower()
    host = (parts.hostname or "").lower()
    if not scheme or not host:
        return None
    try:
        port = parts.port
    except ValueError:
        return None
    if port is None:
        port = 443 if scheme == "https" else 80
    return scheme, host, port


def same_origin(a: str, b: str) -> bool:
    oa, ob = _origin(urlparse(a)), _origin(urlparse(b))
    return oa is not None and oa == ob


def _allowed_host(entry: str, url: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    try:
        port = parsed.port
    except ValueError:
        return False
    if port is None:
        port = 443 if (parsed.scheme or "").lower() == "https" else 80
    if ":" in entry:
        entry_host, _, entry_port = entry.rpartition(":")
        try:
            allowed_port = int(entry_port)
        except ValueError:
            return False
    else:
        entry_host, allowed_port = entry, 443
    return entry_host.lower() == host and allowed_port == port


def _url_problem(url: str) -> str | None:
    try:
        parsed = urlparse(url)
        _ = parsed.port
    except ValueError:
        return REASON_BLOCKED
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return REASON_BLOCKED
    if parsed.username or parsed.password:
        return REASON_BLOCKED
    return None


def _failure_reason(error: runtime.ToolFailure) -> str:
    if error.code in ("invalid_url", "blocked_address"):
        return REASON_BLOCKED
    if error.status:
        return http_reason(error.status)
    if error.transport or error.code == "timeout":
        return REASON_TIMEOUT
    if error.code in ("auth_failed", "missing_credential", "missing_secret"):
        return http_reason(401)
    return REASON_BLOCKED


def _with_query(url: str, params: list[tuple[str, str]]) -> str:
    parsed = urlparse(url)
    query = parsed.query + "&" if parsed.query else ""
    return urlunparse(parsed._replace(query=query + urlencode(params)))


@dataclass
class _Fetched:
    data: bytes | None = None
    reason: str | None = None


async def _fetch(ref: MediaRef, tool: HttpTool | CodeTool, ctx: runtime.ToolContext,
                 client: runtime.SafeHttp, auth_headers: dict[str, str], auth_query: list[tuple[str, str]],
                 auth_reason: str | None) -> _Fetched:
    if problem := _url_problem(ref.url):
        return _Fetched(reason=problem)
    headers = {"User-Agent": runtime.USER_AGENT}
    url = ref.url
    if isinstance(tool, CodeTool):
        if not any(_allowed_host(h, ref.url) for h in tool.allowed_hosts):
            return _Fetched(reason=REASON_BLOCKED)
    else:
        if same_origin(tool.http.url, ref.url):
            if auth_reason:
                return _Fetched(reason=auth_reason)
            headers.update(auth_headers)
            if auth_query:
                url = _with_query(url, auth_query)
    try:
        runtime.check_destination(url)
    except runtime.ToolFailure as e:
        return _Fetched(reason=_failure_reason(e))
    try:
        status, data, cut = await client.get_binary(url, headers, MAX_MEDIA_BYTES)
    except runtime.BlockedAddress:
        return _Fetched(reason=REASON_BLOCKED)
    except runtime.HttpTimeout:
        return _Fetched(reason=REASON_TIMEOUT)
    except runtime.HttpError:
        return _Fetched(reason=REASON_TIMEOUT)
    if 300 <= status < 400:
        return _Fetched(reason=REASON_REDIRECT)
    if status < 200 or status >= 300:
        return _Fetched(reason=http_reason(status))
    if cut:
        return _Fetched(reason=REASON_TOO_LARGE)
    return _Fetched(data=data)


# ---------- validacion (en un hilo) ----------

def _kind_of_bytes(data: bytes) -> str | None:
    if (data.startswith(b"\xff\xd8\xff") or data.startswith(b"\x89PNG\r\n\x1a\n")
            or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP")
            or data[:6] in (b"GIF87a", b"GIF89a")):
        return IMAGE
    if len(data) >= 12 and data[4:8] == b"ftyp":
        return VIDEO
    return None


def _normalize(data: bytes, declared: str | None) -> MediaItem:
    kind = _kind_of_bytes(data)
    if kind is None:
        return MediaItem(reason=REASON_INVALID)
    if declared is not None and declared != kind:
        return MediaItem(tipo=kind, reason=REASON_INVALID)
    try:
        out = _normalize_image(data) if kind == IMAGE else _normalize_video(data)
    except Exception:
        logger.exception("media: fallo al validar un medio")
        return MediaItem(tipo=kind, reason=REASON_INVALID)
    if out.tipo is None:
        out.tipo = kind
    return out


def _normalize_image(data: bytes) -> MediaItem:
    from PIL import Image, ImageOps, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in ("JPEG", "PNG", "WEBP", "GIF"):
                return MediaItem(reason=REASON_INVALID)
            if img.width * img.height > IMAGE_MAX_PIXELS:
                return MediaItem(reason=REASON_TOO_LARGE)
            img = ImageOps.exif_transpose(img)
            alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
            img = img.convert("RGBA" if alpha else "RGB")
            img.thumbnail((IMAGE_MAX_SIDE, IMAGE_MAX_SIDE), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            if alpha:
                img.save(out, "PNG", optimize=True)
                mime, ext = "image/png", "png"
            else:
                img.save(out, "JPEG", quality=88, progressive=True)
                mime, ext = "image/jpeg", "jpg"
            result = out.getvalue()
            if len(result) > IMAGE_MAX_BYTES:
                return MediaItem(reason=REASON_TOO_LARGE)
            return MediaItem(tipo=IMAGE, data=result, mime=mime, ext=ext,
                             sha256=hashlib.sha256(result).hexdigest(), width=img.width, height=img.height)
    except Image.DecompressionBombError:
        return MediaItem(reason=REASON_TOO_LARGE)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        return MediaItem(reason=REASON_INVALID)


def _normalize_video(data: bytes) -> MediaItem:
    import av

    if len(data) > VIDEO_MAX_BYTES:
        return MediaItem(reason=REASON_TOO_LARGE)
    try:
        with tempfile.TemporaryDirectory(prefix="atentina-media-") as td:
            path = Path(td) / "out.mp4"
            with av.open(io.BytesIO(data), options={"format_whitelist": MP4_DEMUXERS}) as inp:
                if "mp4" not in (inp.format.name or "").lower():
                    return MediaItem(reason=REASON_INVALID)
                video = [st for st in inp.streams if st.type == "video"]
                audio = [st for st in inp.streams if st.type == "audio"]
                other = [st for st in inp.streams if st.type not in ("video", "audio")]
                if len(video) != 1 or len(audio) > 1 or other:
                    return MediaItem(reason=REASON_INVALID)
                vctx = video[0].codec_context
                actx = audio[0].codec_context if audio else None
                if vctx is None or vctx.name != "h264":
                    return MediaItem(reason=REASON_INVALID)
                if audio and (actx is None or actx.name != "aac"):
                    return MediaItem(reason=REASON_INVALID)
                width, height = vctx.width, vctx.height
                if not width or not height:
                    return MediaItem(reason=REASON_INVALID)
                duration_us = inp.duration or 0
                if not duration_us and video[0].duration and video[0].time_base:
                    duration_us = round(video[0].duration * video[0].time_base * 1_000_000)
                with av.open(str(path), "w", format="mp4", options={"movflags": "+faststart"}) as out:
                    out.metadata.clear()
                    mapping = {}
                    for st in inp.streams:
                        new_stream = out.add_stream_from_template(st)
                        new_stream.metadata.clear()
                        mapping[st.index] = new_stream
                    for packet in inp.demux():
                        new_stream = mapping.get(packet.stream.index)
                        if new_stream is None or packet.dts is None:
                            continue
                        packet.stream = new_stream
                        out.mux(packet)
            result = path.read_bytes()
    except (av.FFmpegError, OSError, ValueError):
        return MediaItem(reason=REASON_INVALID)
    if len(result) > VIDEO_MAX_BYTES:
        return MediaItem(reason=REASON_TOO_LARGE)
    return MediaItem(tipo=VIDEO, data=result, mime="video/mp4", ext="mp4",
                     sha256=hashlib.sha256(result).hexdigest(), width=width, height=height,
                     duration_ms=round(duration_us / 1000) if duration_us else None)


# ---------- flujo ----------

def _base_item(ref: MediaRef) -> MediaItem:
    return MediaItem(tipo_declarado=ref.tipo, descripcion=ref.descripcion(), caption=ref.caption, host=ref.host)


def _merge(base: MediaItem, normalized: MediaItem, ref: MediaRef) -> MediaItem:
    if normalized.tipo:
        base.tipo = normalized.tipo
    if normalized.reason:
        base.reason = normalized.reason
        return base
    base.data = normalized.data
    base.mime = normalized.mime
    base.ext = normalized.ext
    base.sha256 = normalized.sha256
    base.width = normalized.width
    base.height = normalized.height
    base.duration_ms = normalized.duration_ms
    return base


async def _obtain(refs: list[MediaRef], tool: HttpTool | CodeTool, ctx: runtime.ToolContext) -> list[MediaItem]:
    items = [_base_item(ref) for ref in refs]
    if not refs:
        return items
    pending: list[int] = []
    for i, ref in enumerate(refs):
        if ref.tipo_invalido:
            items[i].reason = REASON_INVALID
        else:
            pending.append(i)
    if not pending:
        return items

    deadline = asyncio.get_running_loop().time() + DOWNLOAD_TIMEOUT_S
    async with runtime.SafeHttp(DOWNLOAD_TIMEOUT_S) as client:
        auth_headers: dict[str, str] = {}
        auth_query: list[tuple[str, str]] = []
        auth_reason: str | None = None
        if isinstance(tool, HttpTool):
            same = [i for i in pending if same_origin(tool.http.url, refs[i].url)]
            if same:
                try:
                    async with asyncio.timeout(max(deadline - asyncio.get_running_loop().time(), 0)):
                        auth_headers, auth_query = await runtime.auth_parts(tool.http.auth, ctx, client)
                except TimeoutError:
                    auth_reason = REASON_TIMEOUT
                except runtime.ToolFailure as e:
                    auth_reason = _failure_reason(e)
                except Exception:
                    logger.exception("media: fallo al preparar la autenticacion")
                    auth_reason = REASON_BLOCKED

        tasks = {
            i: asyncio.create_task(_fetch(refs[i], tool, ctx, client, auth_headers, auth_query, auth_reason))
            for i in pending
        }
        if tasks:
            try:
                async with asyncio.timeout(max(deadline - asyncio.get_running_loop().time(), 0)):
                    await asyncio.gather(*tasks.values(), return_exceptions=True)
            except TimeoutError:
                for task in tasks.values():
                    if not task.done():
                        task.cancel()
            if any(not task.done() for task in tasks.values()):
                await asyncio.gather(*tasks.values(), return_exceptions=True)
            for i, task in tasks.items():
                if task.cancelled():
                    items[i].reason = REASON_TIMEOUT
                    continue
                try:
                    fetched = task.result()
                except asyncio.CancelledError:
                    items[i].reason = REASON_TIMEOUT
                    continue
                except Exception:
                    logger.exception("media: fallo al descargar un medio")
                    items[i].reason = REASON_INVALID
                    continue
                if fetched.reason:
                    items[i].reason = fetched.reason
                elif fetched.data is None:
                    items[i].reason = REASON_INVALID
                else:
                    items[i].data = fetched.data

    to_validate = [i for i in pending if items[i].reason is None and items[i].data is not None]
    if to_validate:
        outcomes = await asyncio.gather(
            *(asyncio.to_thread(_normalize, items[i].data or b"", refs[i].tipo) for i in to_validate),
            return_exceptions=True)
        for i, outcome in zip(to_validate, outcomes):
            if isinstance(outcome, BaseException):
                logger.exception("media: fallo al validar un medio", exc_info=outcome)
                items[i].reason = REASON_INVALID
                items[i].data = None
            else:
                raw = items[i].data
                merged = _merge(items[i], outcome, refs[i])
                if merged.reason:
                    merged.data = None
                    merged.mime = merged.ext = merged.sha256 = None
                    merged.width = merged.height = merged.duration_ms = None
                elif raw is not None and merged.data is None:
                    merged.data = raw
                items[i] = merged
    return items


async def _save(sink: MediaSink, spec: runtime.ToolSpec, item: MediaItem) -> str:
    try:
        state = await sink.save(spec, item)
        return state if isinstance(state, str) else failed(item.reason or REASON_INVALID)
    except Exception:
        logger.exception("media: fallo al guardar un medio")
        return failed(item.reason or REASON_NO_SPACE)


def _fill_result(result: runtime.ToolResult, items: list[MediaItem], states: list[str]) -> None:
    result.media = [{"tipo": item.label, "descripcion": item.descripcion, "host": item.host,
                     "bytes": item.size, "estado": state} for item, state in zip(items, states)]


async def apply(spec: runtime.ToolSpec, result: runtime.ToolResult, ctx: runtime.ToolContext) -> None:
    """Procesa el bloque media de una herramienta ya ejecutada (ok) y completa result.media."""
    if not result.ok or spec.tool.media is None:
        return
    refs = extract(spec, result)
    if not refs:
        result.media = []
        return
    sink = ctx.media
    items = [_base_item(ref) for ref in refs]
    if sink is None or not getattr(sink, "shows", False):
        _fill_result(result, items, [STATE_CHANNEL] * len(items))
        return
    try:
        admitted, reason = sink.admit(len(refs))
        admitted = max(0, min(int(admitted), len(refs)))
    except Exception:
        logger.exception("media: fallo al admitir medios")
        admitted, reason = 0, REASON_NO_SPACE
    obtained = await _obtain(refs[:admitted], spec.tool, ctx)
    items[:admitted] = obtained
    for item in items[admitted:]:
        item.reason = reason or REASON_LIMIT
    states = [await _save(sink, spec, item) for item in items]
    _fill_result(result, items, states)
