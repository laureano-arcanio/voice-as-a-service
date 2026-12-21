"""Archivos de Registros: tipo por bytes mágicos, topes y respuesta de contenido.

Solo se aceptan imágenes (JPEG, PNG, WebP) y video MP4 (`ftyp` con marca `isom`,
`mp41`, `mp42` o `avc1`, la principal o una compatible; el códec H.264/AAC se
comprueba al enviar). El tipo se decide por el contenido, nunca por la extensión ni
por el Content-Type del pedido.
"""
import re

from fastapi import Response
from sqlalchemy import false, func, select

from .config import settings
from .models import MediaFile, Person, PersonPhone
from .phones import canonical_phone

IMAGE_MAX_BYTES = 5 * 1024 * 1024
VIDEO_MAX_BYTES = 16 * 1024 * 1024
MAX_FILE_BYTES = VIDEO_MAX_BYTES
ETIQUETA_MAX = 80
DESCRIPCION_MAX = 500
ID_RE = re.compile(r"[0-9a-fA-F-]{36}")

MIME_IMAGE_JPEG = "image/jpeg"
MIME_IMAGE_PNG = "image/png"
MIME_IMAGE_WEBP = "image/webp"
MIME_VIDEO_MP4 = "video/mp4"
MP4_BRANDS = {b"isom", b"mp41", b"mp42", b"avc1"}
TYPES = {
    MIME_IMAGE_JPEG: "imagen",
    MIME_IMAGE_PNG: "imagen",
    MIME_IMAGE_WEBP: "imagen",
    MIME_VIDEO_MP4: "video",
}


def _mp4_brands(data: bytes) -> list[bytes]:
    """Marcas del box `ftyp`: la principal y las compatibles, sin salir del tamaño del box."""
    if len(data) < 12 or data[4:8] != b"ftyp":
        return []
    size = int.from_bytes(data[:4], "big")
    end = len(data) if size < 16 else min(size, len(data))
    brands = [data[8:12]]
    brands.extend(data[offset:offset + 4] for offset in range(16, end - 3, 4))
    return brands


def detect_mime(data: bytes) -> str | None:
    """El MIME por los bytes mágicos: JPEG, PNG, WebP o MP4 (`ftyp` con una marca MP4)."""
    if data.startswith(b"\xff\xd8\xff"):
        return MIME_IMAGE_JPEG
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return MIME_IMAGE_PNG
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return MIME_IMAGE_WEBP
    if any(brand in MP4_BRANDS for brand in _mp4_brands(data)):
        return MIME_VIDEO_MP4
    return None


def kind_of(mime: str) -> str | None:
    return TYPES.get(mime)


def max_bytes_for(mime: str) -> int:
    return IMAGE_MAX_BYTES if kind_of(mime) == "imagen" else VIDEO_MAX_BYTES


def quota_bytes() -> int:
    """Tope total de archivos por tenant (`REGISTROS_MEDIA_MAX_MB`, default 200)."""
    return settings.media_max_mb * 1024 * 1024


def content_response(data: bytes, mime: str) -> Response:
    """El contenido tal cual, sin que el navegador lo interprete como otra cosa."""
    return Response(
        content=data,
        media_type=mime,
        headers={
            "Content-Security-Policy": "sandbox",
            "X-Content-Type-Options": "nosniff",
        },
    )


def persona_condition(s, tenant_id: str, raw: str):
    """Condición de MediaFile para filtrar por ficha: id de ficha o teléfono canónico.

    Devuelve None si no hay filtro, o una condición falsa si el valor no corresponde a nada.
    """
    raw = raw.strip()
    if not raw:
        return None
    if ID_RE.fullmatch(raw):
        return MediaFile.person_id == raw
    phone = canonical_phone(raw)
    if not phone:
        return false()
    ids = (
        select(PersonPhone.person_id)
        .join(Person, (Person.id == PersonPhone.person_id) & (Person.tenant_id == PersonPhone.tenant_id))
        .where(
            PersonPhone.tenant_id == tenant_id,
            PersonPhone.phone == phone,
            Person.active.is_(True),
        )
    )
    return MediaFile.person_id.in_(ids)


def etiqueta_condition(raw: str):
    raw = raw.strip()
    if not raw:
        return None
    return func.lower(MediaFile.etiqueta) == raw.lower()
