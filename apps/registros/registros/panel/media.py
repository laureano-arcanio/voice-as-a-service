"""Archivos del panel (/panel/api/media): subir, listar por etiqueta o ficha, editar la
descripción, borrar y servir el contenido. Todo filtrado por el tenant de la sesión.

El cuerpo del pedido de subida es crudo (sin multipart) y se lee con corte: Registros se expone
sin tope de cuerpo. El tipo se decide por bytes mágicos, no por extensión ni Content-Type.
"""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import audit
from .. import media as media_lib
from ..auth import CurrentUser, DbSession
from ..db import get_sessionmaker, new_id, utcnow
from ..models import MediaFile, Person, Tenant, User

router = APIRouter(prefix="/panel/api")

PANEL_LIST_LIMIT = 200


def _when(value) -> str | None:
    return f"{value.isoformat()}Z" if value is not None else None


def _person_name(s: Session, tenant_id: str, person_id: str | None) -> str | None:
    if not person_id:
        return None
    return s.scalar(select(Person.name).where(Person.id == person_id, Person.tenant_id == tenant_id))


def _email_of(s: Session, user_id: str | None) -> str | None:
    if not user_id:
        return None
    return s.scalar(select(User.email).where(User.id == user_id))


def _serialize(row, persona_name: str | None, created_by_email: str | None) -> dict:
    return {
        "id": row.id,
        "etiqueta": row.etiqueta,
        "persona_id": row.person_id,
        "persona_name": persona_name,
        "descripcion": row.descripcion,
        "mime": row.mime,
        "tipo": media_lib.kind_of(row.mime),
        "bytes": row.bytes,
        "created_at": _when(row.created_at),
        "created_by": created_by_email,
        "url": f"/panel/api/media/{row.id}/content",
    }


def _get_media(s: Session, tenant_id: str, media_id: str) -> MediaFile:
    if not media_lib.ID_RE.fullmatch(media_id):
        raise HTTPException(404, "No existe ese archivo")
    row = s.scalar(select(MediaFile).where(MediaFile.id == media_id, MediaFile.tenant_id == tenant_id))
    if row is None:
        raise HTTPException(404, "No existe ese archivo")
    return row


def _save_upload(tenant_id: str, user_id: str, user_email: str, etiqueta: str, descripcion: str,
                 persona_id: str | None, mime: str, data: bytes) -> dict:
    with get_sessionmaker()() as s:
        # Lock del tenant: dos subidas a la vez no pasan la cuota por la misma ventana.
        tenant = s.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update())
        if tenant is None or not tenant.active:
            raise HTTPException(401, "Sin sesión")
        persona_name = None
        if persona_id:
            person = s.scalar(select(Person).where(
                Person.id == persona_id, Person.tenant_id == tenant_id, Person.active
            )) if media_lib.ID_RE.fullmatch(persona_id) else None
            if person is None:
                raise HTTPException(404, "No existe esa ficha")
            persona_name = person.name
        used = s.scalar(select(func.coalesce(func.sum(MediaFile.bytes), 0)).where(
            MediaFile.tenant_id == tenant_id
        )) or 0
        if used + len(data) > media_lib.quota_bytes():
            raise HTTPException(413, "No hay espacio para más archivos en este espacio")
        row = MediaFile(
            id=new_id(),
            tenant_id=tenant_id,
            etiqueta=etiqueta,
            person_id=persona_id or None,
            descripcion=descripcion,
            mime=mime,
            bytes=len(data),
            data=data,
            created_by=user_id,
            created_at=utcnow(),
        )
        s.add(row)
        audit.record(s, tenant_id, "media_create", user_id=user_id, person_id=persona_id or None,
                     detail={"media_id": row.id, "etiqueta": etiqueta, "mime": mime, "bytes": len(data)})
        s.commit()
        return _serialize(row, persona_name, user_email)


async def _read_limited(request: Request, limit: int) -> bytes:
    length = request.headers.get("content-length")
    if length:
        try:
            if int(length) > limit:
                raise HTTPException(413, "El archivo no puede pasar de 16 MB")
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise HTTPException(413, "El archivo no puede pasar de 16 MB")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/media", status_code=201)
async def upload_media(
    request: Request,
    user: CurrentUser,
    etiqueta: Annotated[str, Query(max_length=media_lib.ETIQUETA_MAX)] = "",
    descripcion: Annotated[str, Query(max_length=media_lib.DESCRIPCION_MAX)] = "",
    persona: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    etiqueta = etiqueta.strip()
    if not etiqueta:
        raise HTTPException(422, "Falta la etiqueta")
    descripcion = descripcion.strip()
    data = await _read_limited(request, media_lib.MAX_FILE_BYTES)
    mime = media_lib.detect_mime(data)
    if mime is None:
        raise HTTPException(422, "El archivo no es una imagen ni un video MP4 (isom, mp41, mp42, avc1) válido")
    if len(data) > media_lib.max_bytes_for(mime):
        if media_lib.kind_of(mime) == "imagen":
            raise HTTPException(413, "La imagen no puede pasar de 5 MB")
        raise HTTPException(413, "El video no puede pasar de 16 MB")
    persona_id = persona.strip() or None
    return await run_in_threadpool(
        _save_upload, user.tenant_id, user.id, user.email, etiqueta, descripcion, persona_id, mime, data
    )


@router.get("/media")
def list_media(
    user: CurrentUser,
    s: DbSession,
    etiqueta: Annotated[str, Query(max_length=media_lib.ETIQUETA_MAX)] = "",
    persona: Annotated[str, Query(max_length=200)] = "",
) -> dict:
    conditions = [MediaFile.tenant_id == user.tenant_id]
    if (condition := media_lib.etiqueta_condition(etiqueta)) is not None:
        conditions.append(condition)
    if (condition := media_lib.persona_condition(s, user.tenant_id, persona)) is not None:
        conditions.append(condition)
    rows = s.execute(
        select(
            MediaFile.id,
            MediaFile.tenant_id,
            MediaFile.etiqueta,
            MediaFile.person_id,
            MediaFile.descripcion,
            MediaFile.mime,
            MediaFile.bytes,
            MediaFile.created_at,
            MediaFile.created_by,
            Person.name.label("persona_name"),
            User.email.label("created_by_email"),
        )
        .outerjoin(Person, (Person.id == MediaFile.person_id) & (Person.tenant_id == MediaFile.tenant_id))
        .outerjoin(User, User.id == MediaFile.created_by)
        .where(*conditions)
        .order_by(MediaFile.created_at.desc(), MediaFile.id.desc())
        .limit(PANEL_LIST_LIMIT)
    ).all()
    return {"items": [_serialize(row, row.persona_name, row.created_by_email) for row in rows]}


class DescripcionIn(BaseModel):
    descripcion: str = Field(max_length=media_lib.DESCRIPCION_MAX)


@router.put("/media/{media_id}")
def update_media(media_id: str, body: DescripcionIn, user: CurrentUser, s: DbSession) -> dict:
    row = _get_media(s, user.tenant_id, media_id)
    descripcion = body.descripcion.strip()
    if row.descripcion != descripcion:
        row.descripcion = descripcion
        audit.record(s, user.tenant_id, "media_update", user_id=user.id, person_id=row.person_id,
                     detail={"media_id": row.id})
        s.commit()
    return _serialize(row, _person_name(s, user.tenant_id, row.person_id), _email_of(s, row.created_by))


@router.delete("/media/{media_id}", status_code=204)
def delete_media(media_id: str, user: CurrentUser, s: DbSession) -> None:
    row = _get_media(s, user.tenant_id, media_id)
    audit.record(s, user.tenant_id, "media_delete", user_id=user.id, person_id=row.person_id,
                 detail={"media_id": row.id, "etiqueta": row.etiqueta, "mime": row.mime, "bytes": row.bytes})
    s.delete(row)
    s.commit()


@router.get("/media/{media_id}/content")
def media_content(media_id: str, user: CurrentUser, s: DbSession) -> Response:
    row = None
    if media_lib.ID_RE.fullmatch(media_id):
        row = s.execute(
            select(MediaFile.data, MediaFile.mime).where(
                MediaFile.id == media_id, MediaFile.tenant_id == user.tenant_id
            )
        ).first()
    if row is None:
        raise HTTPException(404, "No existe ese archivo")
    return media_lib.content_response(row.data, row.mime)
