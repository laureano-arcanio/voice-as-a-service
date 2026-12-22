import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, Query
from fastapi.responses import FileResponse

from ...config import settings
from ...conversation.recordings import full_recording_path
from ...models import ACTIVE_CALL_STATUSES, CallRow, Contact, ConversationRow
from ...services import calls as service
from ...services import media_serve, media_store, phones
from ...services.errors import Conflict, Invalid, NotFound
from ...services.reports import CallFilter, Reports
from ..deps import (
    AdminPrincipal,
    ClientAdminPrincipal,
    CurrentPrincipal,
    DB,
    Definitions,
    Engine,
    Limit,
    rate_limit,
    scoped_client_id,
)
from ..schemas import (
    CallAnalyzeOut,
    CallBulkDeleteIn,
    CallBulkDeleteOut,
    CallDetail,
    CallHangupOut,
    CallIn,
    CallJoinOut,
    CallPage,
    CallStartedOut,
)
from .agents import FieldQuery, field_conditions

router = APIRouter(tags=["calls"])

# Volver a correr el analisis: un turno de LLM con la conversacion completa. Tope por hora por cliente.
_analyze_limit = Depends(rate_limit("call_analyze", Limit(30, 3600), per="client",
                                    message="Demasiados re-análisis. Probá de nuevo en un rato."))

TzQuery = Annotated[str | None, Query(description="Zona IANA de las fechas (ej. America/Argentina/Buenos_Aires); "
                                                  "default BILLING_TIMEZONE")]
CampaignQuery = Annotated[str | None, Query(description="Solo las llamadas y conversaciones de esa campaña")]


def _filter(p, client_id, agent_id, date_from, date_to, tz, status=None, mode=None, campaign_id=None,
            user_id=None, answered_by=None, phones_: list[str] | None = None, landing=None,
            fields=None) -> CallFilter:
    try:
        zone = ZoneInfo(tz or settings.billing_timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise Invalid(f"Zona horaria inexistente: {tz}") from None
    return CallFilter(client_id=scoped_client_id(p, client_id), agent_id=agent_id, date_from=date_from,
                      date_to=date_to, status=status or [], mode=mode or [], campaign_id=campaign_id, user_id=user_id,
                      answered_by=answered_by, phones=phones_ or [], landing=landing, fields=fields or [], tz=zone)


def _phones(p, db, phone: str | None, contact_id: str | None) -> list[str]:
    """Los E.164 de los filtros `phone` y `contact_id` (el telefono del contacto)."""
    out = []
    if phone:
        try:
            out.append(phones.normalize_phone(phone))
        except ValueError as e:
            raise Invalid(f"Teléfono inválido: {e}", "invalid_phone") from None
    if contact_id:
        contact = db.get(Contact, contact_id)
        if contact is None or not p.can_access(contact.client_id):
            raise NotFound("Contacto inexistente")
        out.append(contact.phone)
    return out


@router.post("/calls", response_model=CallStartedOut, status_code=201,
             responses={429: {"description": "Limite del tier (concurrencia o minutos)"}})
async def start_call(body: CallIn, p: CurrentPrincipal, db: DB, engine: Engine):
    """Con `phone`, llamada saliente; sin el, de prueba por navegador (devuelve join_url).
    429 si el cliente esta al tope de llamadas simultaneas o sin minutos del mes."""
    started = await service.start_call(db, engine, p, service.CallRequest(**body.model_dump()))
    return CallStartedOut(**started.__dict__)


@router.get("/calls", response_model=CallPage)
def list_calls(p: CurrentPrincipal, db: DB, definitions: Definitions,
               client_id: str | None = None, agent_id: str | None = None,
               date_from: datetime.date | None = None, date_to: datetime.date | None = None, tz: TzQuery = None,
               status: Annotated[list[str] | None, Query(description="Uno o varios (status=a&status=b)")] = None,
               mode: Annotated[list[str] | None, Query(description="Uno o varios: entrante, saliente, directa, web, "
                                                                   "prueba, celular, loadtest, whatsapp o api")] = None,
               landing: Annotated[bool | None, Query(description="true: solo las llamadas de prueba de la landing; "
                                                                 "false: sin ellas")] = None,
               campaign_id: CampaignQuery = None,
               user_id: Annotated[str | None, Query(description="Llamadas directas: las que hizo o atendió ese "
                                                                "usuario")] = None,
               answered_by: Annotated[Literal["agent", "team"] | None, Query(
                   description="Entrantes que atendió el agente o el equipo")] = None,
               phone: Annotated[str | None, Query(max_length=32, description=(
                   "Las llamadas con ese teléfono y las conversaciones de WhatsApp de ese número (se normaliza a "
                   "E.164: +5493511234567, 351 123-4567)"))] = None,
               contact_id: Annotated[str | None, Query(description="Las del teléfono de ese contacto de la "
                                                                   "agenda")] = None,
               field: FieldQuery = None,
               limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
    """Conversaciones con su llamada, de la mas nueva a la mas vieja. `phone` y `contact_id` juntos piden los
    dos telefonos a la vez (si son distintos, no hay ninguna)."""
    items, total = Reports(db, definitions).page(
        _filter(p, client_id, agent_id, date_from, date_to, tz, status, mode, campaign_id, user_id, answered_by,
                _phones(p, db, phone, contact_id), landing, field_conditions(db, p, agent_id, field)),
        limit, offset)
    return CallPage(items=items, total=total)


@router.get("/calls/{conversation_id}", response_model=CallDetail)
def get_call(conversation_id: str, p: CurrentPrincipal, db: DB, definitions: Definitions):
    detail = Reports(db, definitions).detail(conversation_id)
    if detail is None or not p.can_access(detail["client_id"]):
        raise NotFound("Conversación inexistente")
    return detail


@router.post("/calls/{conversation_id}/analyze", response_model=CallAnalyzeOut,
             dependencies=[_analyze_limit],
             responses={409: {"description": "Sin análisis o agente propio (external), llamada o análisis en curso"},
                        429: {"description": "Límite por hora del cliente"}})
async def reanalyze_call(conversation_id: str, p: ClientAdminPrincipal, db: DB,
                         definitions: Definitions, engine: Engine,
                         version: Annotated[Literal["conversation", "latest"], Query(
                             description="Versión del agente con la que se extrae: la de la conversación (default) "
                                         "o la última del agente")] = "conversation"):
    """Vuelve a correr el análisis de una conversación: los datos y el resumen quedan como los deje esta corrida
    (lo que no extraiga, en null). Con `version=latest` usa el análisis completo de la última versión del agente
    (prompt, campos, tipos, resumen y etapa del LLM); la conversación conserva su versión. Solo Admin del cliente.
    `pending=true` si al vencer la espera la extracción sigue corriendo en el fondo (no se cancela)."""
    conv = db.get(ConversationRow, conversation_id)
    if conv is None or not p.can_access(conv.client_id):
        raise NotFound("Conversación inexistente")
    if version == "latest":
        if conv.agent_id is None:
            raise Conflict("La última versión del agente no tiene análisis", "no_analysis")
        try:
            _, selected = definitions.current(conv.agent_id, db)
        except KeyError:
            raise Conflict("La última versión del agente no tiene análisis", "no_analysis") from None
    else:
        selected = Reports(db, definitions).workflow(conv)
        if selected is None:
            raise Conflict("La conversación no tiene análisis", "no_analysis")
    if selected.analysis is None or selected.external is not None:
        raise Conflict("La última versión del agente no tiene análisis"
                       if version == "latest" else "La conversación no tiene análisis", "no_analysis")
    call = db.get(CallRow, conversation_id)
    if call is not None and call.status in ACTIVE_CALL_STATUSES:
        raise Conflict("La llamada sigue en curso", "call_in_progress")
    if conv.analysis_status in ("pending", "running"):
        raise Conflict("El análisis de esta llamada todavía está corriendo", "analysis_in_progress")
    if conv.analysis_status in ("armed", "failed"):
        # Lo toma el usuario: la cola no lo vuelve a correr.
        conv.analysis_status, conv.analysis_next_at = None, None
        db.commit()
    await engine.analyze(conversation_id, timeout=15, reset=True, kind="reanalisis", workflow=selected)
    return CallAnalyzeOut(pending=bool(engine.extractions.get(conversation_id)))


@router.post("/calls/{conversation_id}/join", response_model=CallJoinOut,
             responses={409: {"description": "No es una llamada de prueba o ya terminó"}})
def join_test_call(conversation_id: str, p: CurrentPrincipal, db: DB):
    """URL de LiveKit y token para hacer de interesado en una llamada de prueba en curso, desde el
    navegador (la que creó `POST /calls` sin teléfono)."""
    return CallJoinOut(**service.join_test_call(db, p, conversation_id).__dict__)


@router.post("/calls/{conversation_id}/hangup", response_model=CallHangupOut,
             responses={409: {"description": "La llamada no está en curso"}})
async def hang_up_call(conversation_id: str, p: CurrentPrincipal, db: DB):
    """Corta una llamada en curso: cuelga a la otra punta y la llamada termina con
    ended_reason `hangup_by_user`. Para no volver a atender ese número: /blocked-numbers."""
    call = await service.hang_up(db, p, conversation_id)
    return CallHangupOut(status=call.status, ended_reason=call.ended_reason)


@router.delete("/calls/{conversation_id}", status_code=204)
def delete_call(conversation_id: str, _: AdminPrincipal, db: DB):
    """Borra la conversacion con su llamada (y el consumo del mes), su hilo y mensajes de
    WhatsApp, su chat web y sus grabaciones. Solo admin; 409 si la llamada o el chat web
    estan en curso."""
    service.delete_conversation(db, conversation_id)


@router.post("/calls/bulk-delete", response_model=CallBulkDeleteOut)
def bulk_delete_calls(body: CallBulkDeleteIn, _: AdminPrincipal, db: DB):
    """Borra varias conversaciones (las seleccionadas en la UI). Devuelve cuantas habia;
    los ids inexistentes se ignoran. Solo admin; 409 si alguna llamada o chat web esta en curso."""
    return CallBulkDeleteOut(deleted=service.delete_conversations(db, body.ids))


@router.get("/calls/{conversation_id}/recording")
def get_full_recording(conversation_id: str, p: CurrentPrincipal, db: DB, definitions: Definitions):
    """La grabacion completa de la llamada (opcion "Grabar la llamada completa" del numero): Ogg/Opus estereo,
    canal izquierdo quien esta en el telefono y derecho lo que oye. 404 si no hay."""
    detail = Reports(db, definitions).detail(conversation_id)
    if detail is None or not p.can_access(detail["client_id"]):
        raise NotFound("Conversación inexistente")
    path = full_recording_path(conversation_id)
    if not path.is_file():
        raise NotFound("Grabación inexistente")
    return FileResponse(path, media_type="audio/ogg", filename=f"llamada-{conversation_id}.ogg")


@router.get("/calls/{conversation_id}/recordings/{n}")
def get_recording(conversation_id: str, n: int, p: CurrentPrincipal, db: DB, definitions: Definitions):
    """El WAV de ese mensaje (agent.record_audio prendido): CALL_RECORDINGS_DIR/<id>/NNN.wav."""
    detail = Reports(db, definitions).detail(conversation_id)
    if detail is None or not p.can_access(detail["client_id"]):
        raise NotFound("Conversación inexistente")
    path = settings.call_recordings_dir / conversation_id / f"{n:03d}.wav"
    if not path.is_file():
        raise NotFound("Grabación inexistente")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@router.get("/calls/{conversation_id}/media/{media_id}")
def get_call_media(conversation_id: str, media_id: str, p: CurrentPrincipal, db: DB):
    """La imagen o el video que devolvio una herramienta en esa conversacion (tambien del chat web).
    404 si es de otro cliente u otra conversacion, si vencio o si falta el archivo."""
    conv = db.get(ConversationRow, conversation_id)
    if conv is None or not p.can_access(conv.client_id):
        raise NotFound("Medio inexistente")
    row = media_store.get(db, conv.client_id, media_id)
    if row is None or row.conversation_id != conversation_id or not media_serve.available(row):
        raise NotFound("Medio inexistente")
    path = media_store.path_of(row)
    return FileResponse(path, media_type=row.mime, headers={
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "private",
    })


