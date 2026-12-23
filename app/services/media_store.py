"""Guardado, cuota y vencimiento de las imagenes y videos que devuelven las herramientas
(docs/features/HERRAMIENTAS.md).

- Archivo: `RECORDINGS_DIR/media/<client_id>/<sha256>.<ext>`, con `client_id` (UUID) y `sha256` (hex)
  validados antes de armar la ruta. Siempre por temporal + `os.replace` (renueva el mtime, y dos escritores
  del mismo sha256 no se pisan a medias). Si la carpeta desaparece entre el mkdir y el open, se reintenta una vez.
- Fila por medio y llamada en `conversation_media` (rechazados incluidos, sin archivo), con
  `expires_at = created_at + 30 dias`.
- Cuota: suma de `bytes` por `sha256` distinto de las filas vivas no rechazadas del cliente, contra
  `media_storage_mb` efectivo (`services/limits.py`): NULL sin tope, 0 no incluido. La cuota se serializa por
  cliente con advisory lock en Postgres (`pg_advisory_xact_lock`). Con la cuota llena `admit` corta antes de
  descargar si el turno no trae `carry_media`; con `carry_media` se admite para deduplicar por `sha256` en
  `save`, que reutiliza el id llevado sin reservar cupo y rechaza lo nuevo. Disco: `api_content.has_room()`.
- Barrido (`sweep`): borra filas vencidas y la cache `wa_media_uploads` de mas de 25 dias (los devuelve por
  separado), archivos sin fila viva con mtime de mas de 1 h (gracia para un escritor que acaba de escribir el
  archivo y todavia no inserto su fila) y carpetas de clientes que quedan vacias. Guardado y barrido por cliente
  se serializan con el mismo advisory lock y la carpeta se saca dentro del lock, antes del commit. Corre cada
  hora en el lifespan de la app.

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
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..db import get_sessionmaker, utcnow
from ..models import Client, ConversationMedia, KnowledgeMedia, WaMediaUpload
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


def knowledge_root() -> Path:
    """Los archivos de la base de conocimiento (docs/features/CONOCIMIENTO.md, Medios). El barrido de abajo
    solo mira `media/`: estos archivos viven hasta que se borra la entrada, la base o el cliente."""
    return settings.call_recordings_dir / "knowledge"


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


def media_type(mime: str | None) -> str:
    """'imagen' o 'video', como `tool_media.MediaItem.label` (la usa la base de conocimiento en la búsqueda)."""
    return tool_media.LABEL_VIDEO if (mime or "").startswith("video/") else tool_media.LABEL_IMAGE


def client_dir(client_id: str) -> Path:
    return media_root() / _check_uuid(client_id)


def path_of(row: ConversationMedia) -> Path:
    """La ruta del archivo guardado de una fila (rechazada o sin sha/mime: ValueError)."""
    return client_dir(row.client_id) / f"{_check_sha(row.sha256 or '')}.{_ext(row.mime)}"


def _write_file(root: Path, client_id: str, sha256: str, ext: str, data: bytes) -> Path:
    """Escribe por temporal + `os.replace`: renueva el mtime y dos escritores del mismo sha no se pisan a medias.
    Si el barrido borra la carpeta entre el mkdir y el open, se reintenta una vez."""
    directory = root / _check_uuid(client_id)
    final = directory / f"{_check_sha(sha256)}.{ext}"
    for attempt in range(2):
        tmp = directory / f".tmp-{uuid.uuid4().hex}"
        try:
            directory.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, final)
            return final
        except FileNotFoundError:
            tmp.unlink(missing_ok=True)
            if attempt:
                raise
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise


def _lock_client(s: Session, client_id: str) -> None:
    """Advisory lock por cliente hasta el commit: serializa guardado, cuota y barrido de sus archivos en Postgres.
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
    """Bytes guardados del cliente: suma de `bytes` por sha256 distinto de los medios de las herramientas
    (filas vivas no rechazadas) y de la base de conocimiento (knowledge_media, que no vence). El mismo sha en
    las dos tablas cuenta una vez."""
    now = _naive_utc(now)
    q = (select(ConversationMedia.sha256, func.max(ConversationMedia.bytes))
         .where(ConversationMedia.client_id == client_id,
                ConversationMedia.status != STATUS_REJECTED,
                ConversationMedia.sha256.is_not(None),
                ConversationMedia.expires_at > now)
         .group_by(ConversationMedia.sha256))
    by_sha: dict[str, int] = {sha: int(b or 0) for sha, b in s.execute(q).all()}
    for sha, b in s.execute(select(KnowledgeMedia.sha256, func.max(KnowledgeMedia.bytes))
                            .where(KnowledgeMedia.client_id == client_id)
                            .group_by(KnowledgeMedia.sha256)).all():
        by_sha[sha] = max(by_sha.get(sha, 0), int(b or 0))
    return sum(by_sha.values())


def _already_saved(s: Session, client_id: str, sha256: str, now: datetime.datetime) -> bool:
    return s.scalar(select(ConversationMedia.id).where(
        ConversationMedia.client_id == client_id, ConversationMedia.sha256 == sha256,
        ConversationMedia.status != STATUS_REJECTED, ConversationMedia.expires_at > now).limit(1)) is not None \
        or s.scalar(select(KnowledgeMedia.id).where(
            KnowledgeMedia.client_id == client_id, KnowledgeMedia.sha256 == sha256).limit(1)) is not None


def carried_shas(s: Session, client_id: str, ids: list[str]) -> dict[str, str]:
    """{sha256: id} de los medios llevados del turno deshecho (filas vivas del cliente, en el orden de `ids`)."""
    if not ids:
        return {}
    rows = s.execute(select(ConversationMedia.id, ConversationMedia.sha256).where(
        ConversationMedia.client_id == client_id, ConversationMedia.id.in_(ids),
        ConversationMedia.sha256.is_not(None), ConversationMedia.status != STATUS_REJECTED,
        ConversationMedia.expires_at > _naive_utc())).all()
    sha_by_id = {media_id: sha for media_id, sha in rows}
    out: dict[str, str] = {}
    for media_id in ids:
        sha = sha_by_id.get(media_id)
        if sha:
            out.setdefault(sha, media_id)
    return out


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

@dataclass(frozen=True)
class MediaOrigin:
    """Origen de un medio en `conversation_media`: slug y revision. `ToolSpec` tiene los mismos campos y vale
    igual; los medios de la base de conocimiento usan `knowledge:<base>` y la revision de la base."""
    slug: str
    revision: int = 1


class StoreSink:
    """Sumidero de un turno de WhatsApp o del chat web: guarda los medios del cliente y sus filas en la base.
    `carried` es {sha256: id} de los medios del turno deshecho: un medio con ese sha reutiliza el id llevado sin
    reservar cupo y solo el contenido nuevo reserva. `reserve(n)` reserva lugares del tope de 5 del turno (lo
    lleva `TurnTools`, sin await entre chequeo y suma); `media_ids` es la lista del turno donde se agregan los
    ids de los medios guardados (no los rechazados)."""

    shows = True

    def __init__(self, sessions: sessionmaker[Session], client_id: str, conversation_id: str, turn: int,
                 reserve: Callable[[int], int] | None = None, media_ids: list[str] | None = None,
                 carried: dict[str, str] | None = None):
        self.sessions = sessions
        self.client_id = client_id
        self.conversation_id = conversation_id
        self.turn = turn
        self._carried = dict(carried or {})
        self._left = max(0, MAX_MEDIA_PER_TURN - len(self._carried))

        def _reserve(n: int) -> int:
            take = max(0, min(n, self._left))
            self._left -= take
            return take

        self._reserve = reserve or _reserve
        self.media_ids: list[str] = media_ids if media_ids is not None else []

    @property
    def has_carried(self) -> bool:
        """Hay medios llevados del turno deshecho: `save` reserva el cupo de lo nuevo y reutiliza los ids
        llevados por `sha256` (con carried, el llamador no reserva antes)."""
        return bool(self._carried)

    def admit(self, n: int) -> tuple[int, str | None]:
        """Antes de descargar: plan (0 no incluido), cuota y disco, y los lugares del tope de 5 del turno.
        Con la cuota llena se corta salvo que el turno traiga `carry_media`: ahí se admite para que `save`
        deduplique por sha256 (lo llevado reutiliza su id y lo nuevo que no entra queda "sin espacio"). Con
        `carry_media` los lugares se reservan en `save`, solo para el contenido nuevo."""
        n = max(0, int(n))
        if n == 0:
            return 0, None
        try:
            with self.sessions() as s:
                mb = _limit_mb(s, self.client_id)
                if mb == 0:
                    return 0, tool_media.REASON_PLAN
                if mb is not None and not self._carried and used_bytes(s, self.client_id) >= mb * MB:
                    return 0, tool_media.REASON_NO_SPACE
        except Exception:
            logger.exception("media: no se pudo leer la cuota del cliente")
            return 0, tool_media.REASON_NO_SPACE
        if not api_content.has_room():
            return 0, tool_media.REASON_NO_SPACE
        if self._carried:
            return n, None
        take = self._reserve(n)
        return take, tool_media.REASON_LIMIT if take < n else None

    async def save(self, origin: ToolSpec | MediaOrigin, item: tool_media.MediaItem) -> str:
        """Guarda un medio de `origin` (slug y revision) o registra su rechazo con motivo fijo."""
        return await asyncio.to_thread(self._save, origin, item)

    def _row(self, origin: ToolSpec | MediaOrigin, item: tool_media.MediaItem, now: datetime.datetime,
             **values) -> ConversationMedia:
        values.setdefault("turn", self.turn)
        values.setdefault("tool_slug", origin.slug[:64])
        values.setdefault("tool_revision", origin.revision)
        values.setdefault("caption", (item.caption or "")[:1024] or None)
        values.setdefault("source_host", (item.host or "")[:255])
        values.setdefault("created_at", now)
        values.setdefault("expires_at", now + datetime.timedelta(days=EXPIRES_DAYS))
        return ConversationMedia(id=str(uuid.uuid4()), client_id=self.client_id,
                                 conversation_id=self.conversation_id, **values)

    def _reject(self, origin: ToolSpec | MediaOrigin, item: tool_media.MediaItem, reason: str,
                now: datetime.datetime) -> str:
        row = self._row(origin, item, now, sha256=None, mime=None, bytes=None, width=None, height=None,
                        duration_ms=None, status=STATUS_REJECTED, reason=(reason or tool_media.REASON_INVALID)[:64])
        try:
            with self.sessions() as s:
                s.add(row)
                s.commit()
        except Exception:
            logger.exception("media: no se pudo registrar el medio rechazado de %s", origin.slug)
        return tool_media.failed(reason or tool_media.REASON_INVALID)

    def _save(self, origin: ToolSpec | MediaOrigin, item: tool_media.MediaItem) -> str:
        now = utcnow()
        if item.reason:
            return self._reject(origin, item, item.reason, now)
        if item.data is None or not item.sha256 or item.mime not in EXT_BY_MIME:
            return self._reject(origin, item, tool_media.REASON_INVALID, now)
        if item.sha256 in self._carried:
            # El turno rehecho devolvio un medio que ya estaba llevado: se reutiliza su id sin reservar cupo.
            self.media_ids.append(self._carried[item.sha256])
            return tool_media.STATE_SENT
        if self._carried and self._reserve(1) == 0:
            return self._reject(origin, item, tool_media.REASON_LIMIT, now)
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
                        _write_file(media_root(), self.client_id, item.sha256, EXT_BY_MIME[item.mime], item.data)
                    except Exception:
                        logger.exception("media: no se pudo escribir el archivo de %s", origin.slug)
                        reason = tool_media.REASON_NO_SPACE
                    else:
                        row = self._row(origin, item, now, sha256=item.sha256, mime=item.mime,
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
                            logger.exception("media: no se pudo guardar la fila de %s", origin.slug)
                if reason is not None:
                    s.rollback()
        except Exception:
            logger.exception("media: no se pudo comprobar la cuota del cliente")
            reason = tool_media.REASON_NO_SPACE
        if row_failed:
            return tool_media.failed(tool_media.REASON_NO_SPACE)
        if reason is not None:
            return self._reject(origin, item, reason, now)
        self.media_ids.append(row.id)
        return tool_media.STATE_SENT


# ---------- barrido ----------

def sweep(sessions: sessionmaker[Session] | None = None, now: datetime.datetime | None = None) \
        -> tuple[int, int, int]:
    """Borra filas vencidas de medios, la cache de `wa_media_uploads` de mas de 25 dias y archivos sin fila viva
    con mtime de mas de 1 h; saca las carpetas que quedan vacias con el lock del cliente y antes del commit.
    Devuelve (medios vencidos, filas de wa_media_uploads, archivos borrados)."""
    sessions = sessions or get_sessionmaker()
    now = _naive_utc(now)
    cutoff = now - ORPHAN_GRACE
    cutoff_epoch = cutoff.replace(tzinfo=datetime.UTC).timestamp()
    upload_cutoff = now - datetime.timedelta(days=UPLOAD_CACHE_DAYS)
    with sessions() as s:
        expired = s.execute(delete(ConversationMedia).where(ConversationMedia.expires_at <= now)).rowcount or 0
        uploads = s.execute(delete(WaMediaUpload).where(WaMediaUpload.uploaded_at <= upload_cutoff)).rowcount or 0
        s.commit()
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
                try:
                    directory.rmdir()      # solo si quedo vacia; dentro del lock, antes del commit
                except OSError:
                    pass
                s.commit()
    return expired, uploads, files


async def media_sweep_loop(interval: float = SWEEP_SECONDS) -> None:
    """Corre en la app (lifespan): borra los medios vencidos y los archivos huerfanos."""
    while True:
        await asyncio.sleep(interval)
        try:
            expired, uploads, files = await asyncio.to_thread(sweep)
            if expired or uploads or files:
                logger.info("media: barrido borro %d medios vencidos, %d filas de wa_media_uploads y %d archivos",
                            expired, uploads, files)
        except Exception:
            logger.exception("media: fallo el barrido de vencimientos")
