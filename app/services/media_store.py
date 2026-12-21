"""Guardado, cuota y vencimiento de las imagenes y videos que devuelven las herramientas
(docs/features/HERRAMIENTAS.md).

- Archivo: `RECORDINGS_DIR/media/<client_id>/<sha256>.<ext>`, con `client_id` (UUID) y `sha256` (hex)
  validados antes de armar la ruta. Siempre por temporal + `os.replace` (renueva el mtime, y dos escritores
  del mismo sha256 no se pisan a medias).
- Fila por medio y llamada en `conversation_media` (rechazados incluidos, sin archivo), con
  `expires_at = created_at + 30 dias`.
- Cuota: suma de `bytes` por `sha256` distinto de las filas vivas no rechazadas del cliente, contra
  `media_storage_mb` efectivo (`services/limits.py`): NULL sin tope, 0 no incluido. Dos turnos pueden pasarse
  como mucho un turno (no hay lock de cuota entre procesos). Disco: `api_content.has_room()`.
- Barrido (`sweep`): borra filas vencidas, la cache `wa_media_uploads` de mas de 25 dias, archivos sin fila viva
  con mtime de mas de 1 h (gracia para un escritor que acaba de escribir el archivo y todavia no inserto su fila) y
  carpetas de clientes que quedan vacias. Guardado y barrido por cliente se serializan con advisory lock en
  Postgres y el barrido re-comprueba fila viva justo antes de borrar. Corre cada hora en el lifespan de la app.

Lo usan tambien el envio de WhatsApp (T5) y el servidor de medios (T6) con `get`, `path_of`, `live` y
`set_status`; `set_status` no hace commit (lo hace quien llama).
"""
import asyncio
import datetime
import logging
import os
import re
import uuid
from collections.abc import Callable
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..db import get_sessionmaker, utcnow
from ..models import Client, ConversationMedia, WaMediaUpload
from ..tools import media as tool_media
from ..tools.runtime import ToolSpec
from . import api_content
from . import limits as limits_service

logger = logging.getLogger(__name__)

EXPIRES_DAYS = 30
UPLOAD_CACHE_DAYS = 25      # Meta guarda los medios 30 dias; la cache local de wa_media_uploads vence antes
SWEEP_SECONDS = 3600
ORPHAN_GRACE = datetime.timedelta(hours=1)
MAX_MEDIA_PER_TURN = 5
MB = 1024 * 1024

STATUS_OK = "ok"
STATUS_REJECTED = "rechazado"
STATUS_SENT = "enviado"
STATUS_FAILED = "fallido"
STATUSES = (STATUS_OK, STATUS_REJECTED, STATUS_SENT, STATUS_FAILED)

EXT_BY_MIME = {"image/jpeg": "jpg", "image/png": "png", "video/mp4": "mp4"}
MIME_BY_EXT = {ext: mime for mime, ext in EXT_BY_MIME.items()}

_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


# ---------- rutas ----------

def media_root() -> Path:
    return settings.call_recordings_dir / "media"


def _check_uuid(value: str) -> str:
    """El client_id tal cual, que tiene que ser un UUID canonico en minusculas (nada del pedido va a la ruta)."""
    if not isinstance(value, str) or not _UUID_RE.match(value):
        raise ValueError("client_id invalido")
    return value


def _check_sha(value: str) -> str:
    if not isinstance(value, str) or not _SHA_RE.match(value):
        raise ValueError("sha256 invalido")
    return value


def _ext(mime: str | None) -> str:
    ext = EXT_BY_MIME.get(mime or "")
    if ext is None:
        raise ValueError("mime invalido")
    return ext


def client_dir(client_id: str) -> Path:
    return media_root() / _check_uuid(client_id)


def path_of(row: ConversationMedia) -> Path:
    """La ruta del archivo guardado de una fila (rechazada o sin sha/mime: ValueError)."""
    return client_dir(row.client_id) / f"{_check_sha(row.sha256 or '')}.{_ext(row.mime)}"


def _write_file(client_id: str, sha256: str, ext: str, data: bytes) -> Path:
    """Escribe por temporal + `os.replace`: renueva el mtime y dos escritores del mismo sha no se pisan a medias."""
    directory = client_dir(client_id)
    directory.mkdir(parents=True, exist_ok=True)
    final = directory / f"{_check_sha(sha256)}.{ext}"
    tmp = directory / f".tmp-{uuid.uuid4().hex}"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return final


def _lock_client(s: Session, client_id: str) -> None:
    """Advisory lock por cliente hasta el commit: serializa guardado y barrido de sus archivos en Postgres.
    En SQLite (tests) no hay advisory locks: el barrido re-comprueba la fila viva justo antes de borrar."""
    if s.get_bind().dialect.name == "postgresql":
        s.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"media:{client_id}"))))


def _file_has_live_row(s: Session, client_id: str, name: str, now: datetime.datetime) -> bool:
    """True si el archivo `sha.ext` tiene una fila viva del cliente."""
    stem, _, ext = name.rpartition(".")
    mime = MIME_BY_EXT.get(ext)
    if mime is None or not _SHA_RE.match(stem):
        return False
    return s.scalar(select(ConversationMedia.id).where(
        ConversationMedia.client_id == client_id, ConversationMedia.sha256 == stem,
        ConversationMedia.mime == mime, ConversationMedia.expires_at > now).limit(1)) is not None


# ---------- filas y cuota ----------

def _limit_mb(s: Session, client_id: str) -> int | None:
    client = s.get(Client, client_id)
    if client is None:
        return None
    return limits_service.effective_limits(s, client).media_storage_mb


def used_bytes(s: Session, client_id: str, now: datetime.datetime | None = None) -> int:
    """Bytes guardados del cliente: suma de `bytes` por sha256 distinto de las filas vivas no rechazadas."""
    now = _naive_utc(now)
    q = (select(ConversationMedia.sha256, func.max(ConversationMedia.bytes))
         .where(ConversationMedia.client_id == client_id,
                ConversationMedia.status != STATUS_REJECTED,
                ConversationMedia.sha256.is_not(None),
                ConversationMedia.expires_at > now)
         .group_by(ConversationMedia.sha256))
    return sum(int(b or 0) for _, b in s.execute(q).all())


def _already_saved(s: Session, client_id: str, sha256: str, now: datetime.datetime) -> bool:
    return s.scalar(select(ConversationMedia.id).where(
        ConversationMedia.client_id == client_id, ConversationMedia.sha256 == sha256,
        ConversationMedia.status != STATUS_REJECTED, ConversationMedia.expires_at > now).limit(1)) is not None


def _quota_reason(s: Session, client_id: str, sha256: str, size: int, now: datetime.datetime) -> str | None:
    """Motivo fijo si el medio no entra en el plan o en la cuota; None si entra (o no hay tope)."""
    mb = _limit_mb(s, client_id)
    if mb == 0:
        return tool_media.REASON_PLAN
    if mb is None or _already_saved(s, client_id, sha256, now):
        return None
    if used_bytes(s, client_id, now) + size > mb * MB:
        return tool_media.REASON_NO_SPACE
    return None


def get(s: Session, client_id: str, media_id: str) -> ConversationMedia | None:
    """Una fila del cliente (aislada: la de otro cliente da None)."""
    return s.scalar(select(ConversationMedia).where(
        ConversationMedia.id == media_id, ConversationMedia.client_id == client_id))


def live(row: ConversationMedia | None, now: datetime.datetime | None = None) -> bool:
    """Fila viva y no rechazada (puede servirse o reenviarse); el archivo se comprueba con `path_of(row)`."""
    return bool(row is not None and row.status != STATUS_REJECTED and row.expires_at > _naive_utc(now))


def set_status(s: Session, client_id: str, media_id: str, status: str, reason: str | None = None) \
        -> ConversationMedia | None:
    """Cambia el estado (y el motivo) de una fila del cliente. Devuelve la fila o None; no hace commit."""
    if status not in STATUSES:
        raise ValueError(f"estado invalido: {status}")
    row = get(s, client_id, media_id)
    if row is None:
        return None
    row.status = status
    row.reason = reason[:64] if reason else None
    return row


def _naive_utc(value: datetime.datetime | None = None) -> datetime.datetime:
    if value is None:
        return utcnow()
    if value.tzinfo is not None:
        return value.astimezone(datetime.UTC).replace(tzinfo=None)
    return value


# ---------- sumidero del turno ----------

class StoreSink:
    """Sumidero de un turno de WhatsApp o del chat web: guarda los medios del cliente y sus filas en la base.
    `reserve(n)` reserva lugares del tope de 5 del turno (lo lleva `TurnTools`, sin await entre chequeo y suma);
    `media_ids` es la lista del turno donde se agregan los ids de los medios guardados (no los rechazados)."""

    shows = True

    def __init__(self, sessions: sessionmaker[Session], client_id: str, conversation_id: str, turn: int,
                 reserve: Callable[[int], int] | None = None, media_ids: list[str] | None = None):
        self.sessions = sessions
        self.client_id = client_id
        self.conversation_id = conversation_id
        self.turn = turn
        self._left = MAX_MEDIA_PER_TURN

        def _reserve(n: int) -> int:
            take = max(0, min(n, self._left))
            self._left -= take
            return take

        self._reserve = reserve or _reserve
        self.media_ids: list[str] = media_ids if media_ids is not None else []

    def admit(self, n: int) -> tuple[int, str | None]:
        """Antes de descargar: plan (0 no incluido), disco y los lugares del tope de 5 del turno. La cuota no se
        decide aca: `admit` no conoce los sha256, y con la cuota llena un lote puede traer medios ya guardados
        que no ocupan espacio nuevo; `save` los reusa y rechaza los nuevos que no entran."""
        n = max(0, int(n))
        if n == 0:
            return 0, None
        try:
            with self.sessions() as s:
                if _limit_mb(s, self.client_id) == 0:
                    return 0, tool_media.REASON_PLAN
        except Exception:
            logger.exception("media: no se pudo leer la cuota del cliente")
            return 0, tool_media.REASON_NO_SPACE
        if not api_content.has_room():
            return 0, tool_media.REASON_NO_SPACE
        take = self._reserve(n)
        return take, tool_media.REASON_LIMIT if take < n else None

    async def save(self, spec: ToolSpec, item: tool_media.MediaItem) -> str:
        return await asyncio.to_thread(self._save, spec, item)

    def _row(self, spec: ToolSpec, item: tool_media.MediaItem, now: datetime.datetime, **values) -> ConversationMedia:
        values.setdefault("turn", self.turn)
        values.setdefault("tool_slug", spec.slug[:64])
        values.setdefault("tool_revision", spec.revision)
        values.setdefault("caption", (item.caption or "")[:1024] or None)
        values.setdefault("source_host", (item.host or "")[:255])
        values.setdefault("created_at", now)
        values.setdefault("expires_at", now + datetime.timedelta(days=EXPIRES_DAYS))
        return ConversationMedia(id=str(uuid.uuid4()), client_id=self.client_id,
                                 conversation_id=self.conversation_id, **values)

    def _reject(self, spec: ToolSpec, item: tool_media.MediaItem, reason: str, now: datetime.datetime) -> str:
        row = self._row(spec, item, now, sha256=None, mime=None, bytes=None, width=None, height=None,
                        duration_ms=None, status=STATUS_REJECTED, reason=(reason or tool_media.REASON_INVALID)[:64])
        try:
            with self.sessions() as s:
                s.add(row)
                s.commit()
        except Exception:
            logger.exception("media: no se pudo registrar el medio rechazado de %s", spec.slug)
        return tool_media.failed(reason or tool_media.REASON_INVALID)

    def _save(self, spec: ToolSpec, item: tool_media.MediaItem) -> str:
        now = utcnow()
        if item.reason:
            return self._reject(spec, item, item.reason, now)
        if item.data is None or not item.sha256 or item.mime not in EXT_BY_MIME:
            return self._reject(spec, item, tool_media.REASON_INVALID, now)
        reason: str | None = None
        row: ConversationMedia | None = None
        row_failed = False
        try:
            with self.sessions() as s:
                _lock_client(s, self.client_id)
                reason = _quota_reason(s, self.client_id, item.sha256, len(item.data), now)
                if reason is None and not api_content.has_room():
                    reason = tool_media.REASON_NO_SPACE
                if reason is None:
                    try:
                        _write_file(self.client_id, item.sha256, EXT_BY_MIME[item.mime], item.data)
                    except Exception:
                        logger.exception("media: no se pudo escribir el archivo de %s", spec.slug)
                        reason = tool_media.REASON_NO_SPACE
                    else:
                        row = self._row(spec, item, now, sha256=item.sha256, mime=item.mime,
                                        bytes=len(item.data), width=item.width, height=item.height,
                                        duration_ms=item.duration_ms, status=STATUS_OK, reason=None)
                        try:
                            s.add(row)
                            s.commit()
                        except Exception:
                            s.rollback()
                            row = None
                            row_failed = True
                            # El archivo queda huerfano: el barrido lo levanta si no hay otra fila viva que lo use.
                            logger.exception("media: no se pudo guardar la fila de %s", spec.slug)
                if reason is not None:
                    s.rollback()
        except Exception:
            logger.exception("media: no se pudo comprobar la cuota del cliente")
            reason = tool_media.REASON_NO_SPACE
        if row_failed:
            return tool_media.failed(tool_media.REASON_NO_SPACE)
        if reason is not None:
            return self._reject(spec, item, reason, now)
        self.media_ids.append(row.id)
        return tool_media.STATE_SENT


# ---------- barrido ----------

def sweep(sessions: sessionmaker[Session] | None = None, now: datetime.datetime | None = None) -> tuple[int, int]:
    """Borra filas vencidas, la cache de `wa_media_uploads` de mas de 25 dias y archivos sin fila viva con
    mtime de mas de 1 h; saca las carpetas que quedan vacias. Devuelve (filas borradas, archivos borrados)."""
    sessions = sessions or get_sessionmaker()
    now = _naive_utc(now)
    cutoff = now - ORPHAN_GRACE
    cutoff_epoch = cutoff.replace(tzinfo=datetime.UTC).timestamp()
    upload_cutoff = now - datetime.timedelta(days=UPLOAD_CACHE_DAYS)
    with sessions() as s:
        expired = s.execute(delete(ConversationMedia).where(ConversationMedia.expires_at <= now)).rowcount or 0
        uploads = s.execute(delete(WaMediaUpload).where(WaMediaUpload.uploaded_at <= upload_cutoff)).rowcount or 0
        s.commit()
    rows = expired + uploads
    files = 0
    root = media_root()
    if root.is_dir():
        for directory in list(root.iterdir()):
            if not directory.is_dir():
                continue
            try:
                key = _check_uuid(directory.name)
                valid_key = True
            except ValueError:
                key = directory.name
                valid_key = False
            with sessions() as s:
                if valid_key:
                    _lock_client(s, key)
                for entry in list(directory.iterdir()):
                    if not entry.is_file():
                        continue
                    try:
                        if entry.stat().st_mtime >= cutoff_epoch:
                            continue
                    except OSError:
                        logger.warning("media: no se pudo leer el archivo huerfano %s", entry.name)
                        continue
                    # Con el advisory lock del cliente ninguna fila viva puede aparecer entre esta comprobacion
                    # y el unlink; en SQLite (tests) evita borrar un archivo recien guardado despues del stat.
                    if valid_key and _file_has_live_row(s, key, entry.name, now):
                        continue
                    try:
                        entry.unlink()
                        files += 1
                    except OSError:
                        logger.warning("media: no se pudo borrar el archivo huerfano %s", entry.name)
                s.commit()
            try:
                directory.rmdir()      # solo si quedo vacia
            except OSError:
                pass
    return rows, files


async def media_sweep_loop(interval: float = SWEEP_SECONDS) -> None:
    """Corre en la app (lifespan): borra los medios vencidos y los archivos huerfanos."""
    while True:
        await asyncio.sleep(interval)
        try:
            rows, files = await asyncio.to_thread(sweep)
            if rows or files:
                logger.info("media: barrido borro %d filas vencidas y %d archivos", rows, files)
        except Exception:
            logger.exception("media: fallo el barrido de vencimientos")
