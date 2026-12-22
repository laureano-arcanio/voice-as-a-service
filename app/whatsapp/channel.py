"""Canal de WhatsApp por cuenta: Cloud API (Graph) o QR (sidecar wa-qr, docs/features/WHATSAPP_QR.md).

Un `Channel` junta lo que cambia entre transportes: capacidades, destino, envio de texto, nota de voz y
plantilla, marcar leido, bajar un audio y clasificar las fallas de la cuenta. Los envios devuelven el wamid
o None; los textos, notas de voz y plantillas de cada canal aplican su propio destino (Meta sin el 9
argentino, WhatsApp Web tal cual).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from ..config import settings
from . import qr, store
from .graph import GraphClient, GraphError, MediaTooLarge
from .qr import QrClient

logger = logging.getLogger(__name__)

# Extension del archivo que se manda al subir un medio por Cloud (mime de media_store.EXT_BY_MIME).
MEDIA_EXT = {"image/jpeg": "jpg", "image/png": "png", "video/mp4": "mp4"}


def _media_error(error: GraphError) -> bool:
    """Error de Meta al mandar con un media_id cacheado: puede estar vencido. No cuenta un fallo de red
    (pudo salir) ni un token rechazado (reintentar no sirve)."""
    return not error.no_response and not error.is_auth_error


@dataclass(frozen=True)
class Capabilities:
    """Lo que cambia entre transportes: plantillas, boton de respuesta rapida y ventana de 24 h de Meta."""
    templates: bool
    quick_reply: bool
    window_24h: bool


CLOUD = Capabilities(templates=True, quick_reply=True, window_24h=True)
QR = Capabilities(templates=False, quick_reply=False, window_24h=False)


def capabilities(source: str) -> Capabilities:
    """Capacidades de una cuenta segun su `source` (`qr` es el sidecar; el resto, Graph)."""
    return QR if source == qr.SOURCE else CLOUD


def recipient(wa_id: str) -> str:
    """Destino para enviar a un wa_id por Cloud API. Los celulares de Argentina llegan como 549 + 10
    dígitos, pero la lista de destinatarios de prueba los tiene sin el 9 y Meta rechaza
    con 131030; sin el 9 Meta los entrega al mismo contacto (probado el 1-oct-2026)."""
    if wa_id.startswith("549") and len(wa_id) == 13 and wa_id.isdigit():
        return "54" + wa_id[3:]
    return wa_id


def _wamid(data) -> str | None:
    """El wamid de la respuesta de Meta: `messages[0].id`, o None si no viene."""
    messages = data.get("messages") if isinstance(data, dict) else None
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        return messages[0].get("id")
    return None


def _size(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


class Channel(Protocol):
    caps: Capabilities

    async def send_text(self, wa_id: str, body: str) -> str | None: ...

    async def send_voice_note(self, wa_id: str, ogg: bytes) -> str | None: ...

    async def send_media(self, wa_id: str, kind: str, data: bytes, mime: str, caption: str,
                         sha256: str) -> str | None: ...

    async def send_template(self, wa_id: str, name: str, language: str,
                            params: list[str] | None = None) -> str | None: ...

    async def mark_read(self, wamid: str) -> None: ...

    async def fetch_audio(self, media: dict, max_bytes: int) -> tuple[bytes, str]: ...

    def account_reason(self, error: GraphError) -> str | None: ...

    async def aclose(self) -> None: ...


class CloudChannel:
    """Cloud API de Meta (`GraphClient`): el destino es `recipient()` y un 190/401 es `token_rejected`.
    Con `account_id` y `sessions` cachea el media_id de cada medio subido (`wa_media_uploads`, 25 dias)."""

    caps = CLOUD

    def __init__(self, graph: GraphClient, phone_number_id: str, *,
                 account_id: str | None = None, sessions=None):
        self._graph = graph
        self._pnid = phone_number_id
        self._account_id = account_id
        self._sessions = sessions

    async def aclose(self) -> None:
        await self._graph.aclose()

    async def send_text(self, wa_id: str, body: str) -> str | None:
        return _wamid(await self._graph.send_text(self._pnid, recipient(wa_id), body))

    async def send_voice_note(self, wa_id: str, ogg: bytes) -> str | None:
        media_id = await self._graph.upload_media(self._pnid, ogg)
        data = await self._graph.send_audio(self._pnid, recipient(wa_id), media_id,
                                            voice=settings.wa_audio_voice_flag)
        return _wamid(data)

    async def send_media(self, wa_id: str, kind: str, data: bytes, mime: str, caption: str,
                         sha256: str) -> str | None:
        """Sube la imagen o el video (cache por cuenta y sha256) y lo manda. Si Meta rechaza el envio
        con un media_id cacheado, borra la cache y sube una vez mas."""
        if kind not in ("image", "video"):
            raise GraphError(f"tipo de medio invalido: {kind}", status=400)
        if not data:
            raise GraphError("medio vacio")
        to = recipient(wa_id)
        filename = f"{kind}.{MEDIA_EXT.get(mime, 'bin')}"
        media_id = self._cached(sha256)
        if media_id is not None:
            try:
                return _wamid(await self._send_media(to, kind, media_id, caption))
            except GraphError as e:
                if not _media_error(e):
                    raise
                self._drop(sha256)
        media_id = await self._graph.upload_media(self._pnid, data, mime, filename)
        self._save(sha256, media_id)
        return _wamid(await self._send_media(to, kind, media_id, caption))

    async def _send_media(self, to: str, kind: str, media_id: str, caption: str) -> dict:
        if kind == "image":
            return await self._graph.send_image(self._pnid, to, media_id, caption)
        return await self._graph.send_video(self._pnid, to, media_id, caption)

    def _cacheable(self, sha256: str) -> bool:
        return bool(sha256 and self._account_id and self._sessions is not None)

    def _cached(self, sha256: str) -> str | None:
        if not self._cacheable(sha256):
            return None
        try:
            with self._sessions() as s:
                return store.cached_media_id(s, self._account_id, sha256)
        except Exception:
            logger.warning("wa: no se pudo leer la cache de media pnid=%s", self._pnid)
            return None

    def _save(self, sha256: str, media_id: str) -> None:
        if not self._cacheable(sha256):
            return
        try:
            with self._sessions() as s:
                store.record_media_upload(s, self._account_id, sha256, media_id)
                s.commit()
        except Exception:
            logger.warning("wa: no se pudo guardar la cache de media pnid=%s", self._pnid)

    def _drop(self, sha256: str) -> None:
        if not self._cacheable(sha256):
            return
        try:
            with self._sessions() as s:
                store.drop_media_upload(s, self._account_id, sha256)
                s.commit()
        except Exception:
            logger.warning("wa: no se pudo borrar la cache de media pnid=%s", self._pnid)

    async def send_template(self, wa_id: str, name: str, language: str,
                            params: list[str] | None = None) -> str | None:
        data = await self._graph.send_template(self._pnid, recipient(wa_id), name, language, params)
        return _wamid(data)

    async def mark_read(self, wamid: str) -> None:
        await self._graph.mark_read(self._pnid, wamid)

    async def fetch_audio(self, media: dict, max_bytes: int) -> tuple[bytes, str]:
        """Baja el audio entrante: metadata, tope por `file_size`, descarga desde la url de Meta y mime."""
        if not media.get("id"):
            raise GraphError("audio sin media id")
        # Sin phone_number_id: Meta lo usa para exigir que coincida con el numero que
        # *subio* el media, y este lo subio el cliente.
        meta = await self._graph.get_media(str(media["id"]))
        size = _size(meta.get("file_size"))
        if size is not None and size > max_bytes:
            raise MediaTooLarge(f"media de {size} bytes, tope {max_bytes}")
        if not meta.get("url"):
            raise GraphError("media sin url")
        data = await self._graph.download_media(str(meta["url"]), max_bytes)
        mime = str(meta.get("mime_type") or media.get("mime_type") or "")
        return data, mime

    def account_reason(self, error: GraphError) -> str | None:
        return "token_rejected" if error.is_auth_error else None


class QrChannel:
    """WhatsApp por QR (`QrClient` del sidecar): el destino es el `wa_id` tal cual y el wamid lleva
    el prefijo `<session_id>:` (los id de Baileys no son unicos entre cuentas)."""

    caps = QR

    def __init__(self, client: QrClient):
        self._client = client

    @property
    def session_id(self) -> str:
        return self._client.session_id

    def _wamid(self, raw_id: str) -> str:
        return f"{self._client.session_id}:{raw_id}"

    async def aclose(self) -> None:
        await self._client.aclose()

    async def send_text(self, wa_id: str, body: str) -> str:
        return self._wamid(await self._client.send_text(wa_id, body))

    async def send_voice_note(self, wa_id: str, ogg: bytes) -> str:
        raw = await self._client.send_audio(wa_id, ogg, voice=settings.wa_audio_voice_flag)
        return self._wamid(raw)

    async def send_media(self, wa_id: str, kind: str, data: bytes, mime: str, caption: str,
                         sha256: str) -> str:
        raw = await self._client.send_media(wa_id, data, kind, mime, caption)
        return self._wamid(raw)

    async def send_template(self, wa_id: str, name: str, language: str,
                            params: list[str] | None = None) -> None:
        raise GraphError("WhatsApp por QR no admite plantillas", status=501)

    async def mark_read(self, wamid: str) -> None:
        prefix = f"{self._client.session_id}:"
        raw = wamid[len(prefix):] if wamid.startswith(prefix) else wamid
        await self._client.mark_read(raw)

    async def fetch_audio(self, media: dict, max_bytes: int) -> tuple[bytes, str]:
        if not media.get("id"):
            raise GraphError("audio sin media id")
        data = await self._client.download(str(media["id"]), max_bytes)
        return data, str(media.get("mime_type") or qr.AUDIO_MIME)

    def account_reason(self, error: GraphError) -> str | None:
        """Falla de la cuenta y no de la persona: los codigos del sidecar (sessions.mjs)."""
        if error.status == 429:
            return "send_limit"
        if error.status in (409, 404):
            return "not_connected"
        if error.status == 0 or error.status == 401 or error.status >= 500:
            return "channel_unavailable"
        return None


GraphFactory = Callable[[str], GraphClient]
QrFactory = Callable[[str], QrClient]


def _default_graph(token: str) -> GraphClient:
    return GraphClient(token, version=settings.wa_graph_version)


def for_account(source: str, phone_number_id: str, token: str,
                graph_factory: GraphFactory | None = None, qr_factory: QrFactory | None = None,
                *, account_id: str | None = None, sessions=None) -> Channel:
    """El canal de una cuenta. `token` es el de Graph (cifrado en la cuenta); QR no usa token de Meta.
    `account_id` y `sessions` habilitan la cache de media subido de Cloud."""
    if capabilities(source).templates:
        graph = (graph_factory or _default_graph)(token)
        return CloudChannel(graph, phone_number_id, account_id=account_id, sessions=sessions)
    client = (qr_factory or qr.make_client)(phone_number_id)
    return QrChannel(client)
