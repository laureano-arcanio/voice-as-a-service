"""Medios de la base de conocimiento (docs/features/CONOCIMIENTO.md, Medios): fotos y videos de una entrada.

- Archivo: `RECORDINGS_DIR/knowledge/<client_id>/<sha256>.<ext>` con `media_store._write_file` parametrizado
  por raíz (el barrido de `media_store` solo mira `media/`, así que estos archivos viven hasta que se borra
  la entrada, la base o el cliente).
- Cuota compartida con los medios de las herramientas: `media_store.used_bytes` y `_already_saved` cuentan
  por `sha256` distinto en las dos tablas; subir y borrar toman `media_store._lock_client`. `media_storage_mb
  == 0`: 403. Hasta 5 por entrada (409). La descripción es obligatoria (hasta 200) y es lo que la búsqueda ve.
- Cualquier cambio rehace `media_text` de la entrada, sube la `revision` de la base y deja el embedding en
  NULL (`knowledge.refresh_media(..., embed=False)`), sin llamar al proveedor dentro del lock; lo embebe el
  barrido (`embed_pending`) o una tarea en segundo plano después de responder.
"""
import base64
import logging
import shutil
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..conversation.models import KNOWLEDGE_MEDIA_NOT_AVAILABLE, KNOWLEDGE_MEDIA_NOT_OFFERED
from ..db import utcnow
from ..models import KnowledgeBase, KnowledgeEntry, KnowledgeMedia
from ..tools import media as tool_media
from ..tools import runtime
from . import api_content
from . import knowledge as knowledge_service
from . import media_store
from .errors import Conflict, Forbidden, Invalid, NotFound

logger = logging.getLogger(__name__)

MAX_MEDIA_PER_ENTRY = 5
MAX_DESCRIPTION = 200


def _check_description(description: str) -> str:
    description = (description or "").strip()
    if not description:
        raise Invalid("La descripción es obligatoria.", "invalid_knowledge_media",
                      [{"path": "description", "message": "obligatoria (qué muestra, para la búsqueda)"}])
    if len(description) > MAX_DESCRIPTION:
        raise Invalid(f"La descripción puede tener hasta {MAX_DESCRIPTION} caracteres.",
                      "invalid_knowledge_media",
                      [{"path": "description", "message": f"hasta {MAX_DESCRIPTION} caracteres"}])
    return description


def check_media_plan(s: Session, client_id: str) -> int | None:
    """`media_storage_mb == 0`: 403 `media_not_in_plan`; si no, devuelve el tope (None = sin tope)."""
    mb = media_store._limit_mb(s, client_id)
    if mb == 0:
        raise Forbidden("Tu plan no incluye fotos ni videos.", "media_not_in_plan")
    return mb


def _file_path(client_id: str, sha256: str, mime: str) -> Path:
    return media_store.knowledge_root() / media_store._check_uuid(client_id) \
        / f"{media_store._check_sha(sha256)}.{media_store._ext(mime)}"


def path_of(row: KnowledgeMedia) -> Path:
    return _file_path(row.client_id, row.sha256, row.mime)


def list_media(s: Session, client_id: str, entry: KnowledgeEntry) -> list[KnowledgeMedia]:
    return list(s.scalars(select(KnowledgeMedia).where(
        KnowledgeMedia.client_id == client_id, KnowledgeMedia.entry_id == entry.id)
        .order_by(KnowledgeMedia.position, KnowledgeMedia.created_at, KnowledgeMedia.id)))


def get_media(s: Session, client_id: str, media_id: str) -> KnowledgeMedia:
    row = s.scalar(select(KnowledgeMedia).where(
        KnowledgeMedia.id == media_id, KnowledgeMedia.client_id == client_id))
    if row is None:
        raise NotFound(f"Medio inexistente: {media_id}")
    return row


def entry_paths(s: Session, entry_id: str) -> list[Path]:
    """Los archivos de los medios de una entrada, antes de borrarla (CASCADE)."""
    return [path_of(r) for r in s.scalars(select(KnowledgeMedia).where(KnowledgeMedia.entry_id == entry_id))]


def base_paths(s: Session, base_id: str) -> list[Path]:
    """Los archivos de todos los medios de una base, antes de borrarla."""
    return [path_of(r) for r in s.scalars(
        select(KnowledgeMedia).join(KnowledgeEntry, KnowledgeEntry.id == KnowledgeMedia.entry_id)
        .where(KnowledgeEntry.base_id == base_id))]


def _count(s: Session, entry_id: str) -> int:
    return s.scalar(select(func.count()).select_from(KnowledgeMedia)
                    .where(KnowledgeMedia.entry_id == entry_id)) or 0


# ---------- subir ----------

def upload(s: Session, client_id: str, entry: KnowledgeEntry, data: bytes, description: str,
           user_id: str | None = None) -> KnowledgeMedia:
    """Valida (normaliza en el hilo que llama), chequea tope, plan, cuota y disco, escribe el archivo y la
    fila, y rehace media_text y la revisión; no llama al proveedor de embeddings (la entrada queda con
    embedding NULL, lo hace el barrido o la tarea en segundo plano después del commit). No commitea: lo
    hace la ruta."""
    description = _check_description(description)
    check_media_plan(s, client_id)
    item = tool_media._normalize(data, None)
    if item.reason:
        raise Invalid(item.reason, "media_too_large" if item.reason == tool_media.REASON_TOO_LARGE
                      else "media_invalid")
    media_store._lock_client(s, client_id)
    position = _count(s, entry.id)
    if position >= MAX_MEDIA_PER_ENTRY:
        raise Conflict(f"Hasta {MAX_MEDIA_PER_ENTRY} medios por entrada.", "knowledge_media_limit")
    now = utcnow()
    reason = media_store._quota_reason(s, client_id, item.sha256, len(item.data), now)
    if reason is not None or not api_content.has_room():
        raise Invalid(tool_media.REASON_NO_SPACE, "media_no_space")
    media_store._write_file(media_store.knowledge_root(), client_id, item.sha256, item.ext, item.data)
    row = KnowledgeMedia(client_id=client_id, entry_id=entry.id, sha256=item.sha256, mime=item.mime,
                         bytes=len(item.data), width=item.width, height=item.height,
                         duration_ms=item.duration_ms, description=description, position=position)
    s.add(row)
    s.flush()
    knowledge_service.refresh_media(s, entry, user_id=user_id, embed=False)
    return row


# ---------- editar y borrar ----------

def update_media(s: Session, client_id: str, media_id: str, *, description: str | None = None,
                 position: int | None = None, user_id: str | None = None) -> KnowledgeMedia:
    row = get_media(s, client_id, media_id)
    entry = s.get(KnowledgeEntry, row.entry_id)
    if entry is None:
        raise NotFound(f"Medio inexistente: {media_id}")
    if description is not None:
        row.description = _check_description(description)
    if position is not None:
        row.position = position
    s.flush()
    knowledge_service.refresh_media(s, entry, user_id=user_id, embed=False)
    return row


def delete_media(s: Session, client_id: str, media_id: str, user_id: str | None = None) -> Path:
    """Borra la fila (y rehace media_text y la revisión, sin embedding: queda NULL para el barrido).
    Devuelve el archivo para borrar tras el commit con `drop_files`."""
    row = get_media(s, client_id, media_id)
    path = path_of(row)
    entry = s.get(KnowledgeEntry, row.entry_id)
    s.delete(row)
    s.flush()
    if entry is not None:
        knowledge_service.refresh_media(s, entry, user_id=user_id, embed=False)
    return path


def drop_files(s: Session, client_id: str, paths: list[Path]) -> None:
    """Después del commit que borró los medios: saca cada archivo que ningún `knowledge_media` del cliente
    sigue usando, bajo el advisory lock (serializa con una subida concurrente del mismo sha)."""
    if not paths:
        return
    media_store._lock_client(s, client_id)
    for path in paths:
        try:
            sha = path.stem
        except Exception:
            continue
        if s.scalar(select(KnowledgeMedia.id).where(
                KnowledgeMedia.client_id == client_id, KnowledgeMedia.sha256 == sha).limit(1)):
            continue
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("knowledge_media: no se pudo borrar el archivo %s", path.name)
    s.commit()


def drop_client(client_id: str) -> None:
    """Al borrar el cliente: toda su carpeta de medios de la base."""
    shutil.rmtree(media_store.knowledge_root() / media_store._check_uuid(client_id), ignore_errors=True)


# ---------- envio en la conversacion (send_media) ----------

@dataclass
class SendItem:
    """Un id pedido con send_media ya validado: o trae el `MediaItem` para el StoreSink (con la entrada y la
    base, para la traza y el origen) o el motivo fijo de rechazo."""
    id: str
    estado: str | None = None
    entry_id: str | None = None
    base: str | None = None
    base_revision: int = 1
    item: tool_media.MediaItem | None = None


def resolve_for_send(sessions, client_id: str, base_slugs: list[str], offered: list[str], ids: list[str]) \
        -> list[SendItem]:
    """Valida los ids de send_media (Diseño 8): salio de una busqueda de esta conversacion (en `offered`) y es
    de una entrada habilitada de una base actual del agente, del cliente, con archivo. Lee el archivo y arma el
    MediaItem (sha, mime, medidas, caption = descripcion). Corre en un hilo (app/conversation/engine.py)."""
    seen = set(offered)
    bases = set(base_slugs)
    out: list[SendItem] = []
    with sessions() as s:
        for raw_id in ids if isinstance(ids, list) else []:
            # Un id que no es texto no salió de una búsqueda: se rechaza con el motivo fijo.
            media_id = raw_id if isinstance(raw_id, str) else str(raw_id)
            if not isinstance(raw_id, str) or media_id not in seen:
                out.append(SendItem(id=media_id, estado=KNOWLEDGE_MEDIA_NOT_OFFERED))
                continue
            row = s.execute(
                select(KnowledgeMedia, KnowledgeEntry.id, KnowledgeBase.slug, KnowledgeBase.revision)
                .join(KnowledgeEntry, KnowledgeEntry.id == KnowledgeMedia.entry_id)
                .join(KnowledgeBase, KnowledgeBase.id == KnowledgeEntry.base_id)
                .where(KnowledgeMedia.id == media_id, KnowledgeMedia.client_id == client_id,
                       KnowledgeEntry.client_id == client_id, KnowledgeBase.client_id == client_id,
                       KnowledgeBase.slug.in_(bases), KnowledgeEntry.enabled.is_(True))).first()
            if row is None:
                out.append(SendItem(id=media_id, estado=KNOWLEDGE_MEDIA_NOT_AVAILABLE))
                continue
            media, entry_id, base_slug, base_revision = row
            try:
                data = path_of(media).read_bytes()
                ext = media_store._ext(media.mime)
            except (OSError, ValueError):
                out.append(SendItem(id=media_id, estado=KNOWLEDGE_MEDIA_NOT_AVAILABLE,
                                    entry_id=entry_id, base=base_slug, base_revision=base_revision))
                continue
            kind = tool_media.VIDEO if (media.mime or "").startswith("video/") else tool_media.IMAGE
            item = tool_media.MediaItem(
                tipo=kind, tipo_declarado=kind, descripcion=media.description, caption=media.description,
                host="", data=data, mime=media.mime, ext=ext, sha256=media.sha256,
                width=media.width, height=media.height, duration_ms=media.duration_ms)
            out.append(SendItem(id=media_id, entry_id=entry_id, base=base_slug,
                                base_revision=base_revision, item=item))
    return out


# ---------- origen del MCP (url o base64) ----------

def decode_base64(value: str) -> bytes:
    try:
        data = base64.b64decode(value, validate=True)
    except (ValueError, TypeError):
        raise Invalid("data_base64 no es base64 válido.", "invalid_knowledge_media") from None
    if len(data) > tool_media.MAX_MEDIA_BYTES:
        raise Invalid(tool_media.REASON_TOO_LARGE, "media_too_large")
    return data


async def download(url: str) -> bytes:
    """Baja el archivo de una `url` https pública (como los medios de las herramientas): chequeo de destino,
    10 s y 16 MB, sin redirects."""
    try:
        runtime.check_destination(url)
    except runtime.ToolFailure:
        raise Invalid(tool_media.REASON_BLOCKED, "media_blocked") from None
    try:
        async with runtime.SafeHttp(tool_media.DOWNLOAD_TIMEOUT_S) as client:
            status, data, cut = await client.get_binary(
                url, {"User-Agent": runtime.USER_AGENT}, tool_media.MAX_MEDIA_BYTES)
    except runtime.BlockedAddress:
        raise Invalid(tool_media.REASON_BLOCKED, "media_blocked") from None
    except (runtime.HttpTimeout, runtime.HttpError):
        raise Invalid(tool_media.REASON_TIMEOUT, "media_timeout") from None
    if 300 <= status < 400:
        raise Invalid(tool_media.REASON_REDIRECT, "media_redirect")
    if status < 200 or status >= 300:
        raise Invalid(f"HTTP {status}", "media_http_error")
    if cut:
        raise Invalid(tool_media.REASON_TOO_LARGE, "media_too_large")
    return data
