"""Equipo del cliente, areas de derivacion y eventos (docs/features/EQUIPO_TELEFONIA.md). El cliente ve y carga
lo suyo; un admin indica `client_id`. La escritura es de un Admin del cliente; dar acceso, rol o invitación y
borrar a una persona con usuario, solo con la sesión del panel (ni API key ni OAuth)."""
import datetime
from typing import Annotated

from fastapi import APIRouter, Query

from ...config import settings
from ...mail import notify
from ...models import Client, HandoffArea, User, WaAccount
from ...services import events as events_service
from ...services import handoff, ip_phones, team_access
from ...services.errors import Forbidden, Invalid, NotFound
from ...services.ratelimit import Limit, RateLimited
from ...services.security import Principal
from ...whatsapp import campaigns, channel, signup
from ..deps import DB, ClientAdminPrincipal, CurrentPrincipal, api_limiter, scoped_client_id
from ..schemas import (
    EventOut,
    HandoffAreaIn,
    HandoffAreaOut,
    HandoffAreaPatch,
    HandoffDefaultsOut,
    HoldMusicOut,
    InviteOut,
    IpPhoneCredentialsOut,
    IpPhoneStatusOut,
    TeamMemberCreatedOut,
    TeamMemberIn,
    TeamMemberOut,
    TeamMemberPatch,
)

router = APIRouter(tags=["handoff"])
HOUR = 3600


def _client(db, p: Principal, client_id: str | None) -> Client:
    cid = scoped_client_id(p, client_id)
    if cid is None:
        raise Invalid("Indicá client_id")
    client = db.get(Client, cid)
    if client is None:
        raise NotFound("Cliente inexistente")
    return client


def _require_panel(p: Principal) -> None:
    """Dar acceso, rol o invitación y borrar a una persona con usuario: solo desde el panel."""
    if p.kind != "user" or p.oauth:
        raise Forbidden("Esta acción se hace desde el panel, con la sesión de un Admin", "panel_user_required")


def _invite_limit(client_id: str) -> None:
    try:
        api_limiter.consume(f"team_invites:{client_id}", [Limit(settings.team_invites_per_hour, HOUR)],
                            "Mandaste muchas invitaciones. Probá de nuevo en un rato.")
    except RateLimited as e:
        e.code = "too_many_invites"
        raise


def _out(db, member, statuses: dict[str, str] | None = None) -> TeamMemberOut:
    user = db.get(User, member.user_id) if member.user_id else None
    ip_phone = ip_phones.member_out(member, statuses if statuses is not None else ip_phones.read_status())
    return TeamMemberOut.model_validate(member).model_copy(update={
        "email": user.email if user else None,
        "role": user.client_role if user else None,
        "panel_access": bool(user and user.active),
        "last_login_at": user.last_login_at if user else None,
        "ip_phone": IpPhoneStatusOut(**ip_phone) if ip_phone else None,
    })


def _area_out(db, area: HandoffArea, usage: dict | None = None) -> HandoffAreaOut:
    usage = usage if usage is not None else handoff.areas_usage(db, [area])[area.id]
    return HandoffAreaOut.model_validate({
        **{c: getattr(area, c) for c in HandoffAreaOut.model_fields if hasattr(area, c)},
        "member_ids": handoff.area_member_ids(db, area.id),
        "schedule_text": handoff.describe_schedule(area.schedule),
        "open_now": handoff.is_open(area.schedule),
        "messages": area.messages or {},
        "used_by": usage,
    })


def _check_whatsapp_templates(db, client_id: str, saved: dict | None, raw: dict | None) -> None:
    """Las plantillas nuevas o cambiadas del `whatsapp` tienen que estar aprobadas en la cuenta y llevar un valor por
    cada variable. Se pide a Meta antes de tocar la base (un token rechazado hace commit). Sin lista (cuenta de otro
    cliente, Meta caida), no se comprueba: validate_whatsapp da su error o se guarda."""
    changed = handoff.changed_templates(saved, raw)
    account = db.get(WaAccount, raw.get("account_id") or "") if changed else None
    if account is None or account.client_id != client_id or not channel.capabilities(account.source).templates:
        return
    templates = signup.templates_or_none(db, account)
    if templates is not None:
        handoff.check_templates(changed, templates, campaigns.body_params)


# ---------- equipo ----------

@router.get("/team", response_model=list[TeamMemberOut])
def list_team(p: CurrentPrincipal, db: DB, client_id: str | None = None):
    statuses = ip_phones.read_status()
    return [_out(db, m, statuses) for m in handoff.list_members(db, scoped_client_id(p, client_id))]


@router.post("/team", response_model=TeamMemberCreatedOut, status_code=201)
def create_member(body: TeamMemberIn, p: ClientAdminPrincipal, db: DB, client_id: str | None = None):
    """Suma una persona al equipo. El teléfono (Argentina) sirve para transferirle llamadas y, con
    `whatsapp_notify`, para avisarle por WhatsApp. Cuenta para el tope del plan (`max_team_members`).
    Con `email` le da acceso al panel (rol `user` por defecto) y le manda la invitación. Con `ip_phone` crea su
    cuenta de teléfono IP; los datos para cargar en el equipo se piden con `POST /team/{id}/ip-phone`."""
    client = _client(db, p, client_id)
    if body.email or body.role:
        _require_panel(p)
    if body.role and not body.email:
        raise Invalid("Para darle un rol a una persona, dale acceso al panel con su email", "access_required")
    if body.email:
        _invite_limit(client.id)
    member = handoff.create_member(db, client, name=body.name, phone=body.phone, active=body.active,
                                   whatsapp_notify=body.whatsapp_notify, with_access=bool(body.email),
                                   ip_phone=body.ip_phone)
    user = team_access.give_access(db, member, str(body.email), body.role) if body.email else None
    db.commit()
    ip_phones.sync_accounts(db)
    invite = None
    if user is not None:
        result = notify.invite(user, client)
        invite = InviteOut(email=user.email, status=result.status, error=result.error)
    return TeamMemberCreatedOut(**_out(db, member).model_dump(), invite=invite)


@router.patch("/team/{member_id}", response_model=TeamMemberCreatedOut)
def update_member(member_id: str, body: TeamMemberPatch, p: ClientAdminPrincipal, db: DB):
    member = handoff.get_member(db, scoped_client_id(p, None), member_id)
    changes = body.model_dump(exclude_unset=True)
    email = changes.pop("email", None)
    role = changes.pop("role", None)
    panel_access = changes.pop("panel_access", None)
    user = db.get(User, member.user_id) if member.user_id else None
    touched_access = email is not None or role is not None or panel_access is not None
    if touched_access:
        _require_panel(p)
    if email is not None and user is not None:
        raise Invalid("Esta persona ya tiene acceso al panel: el email lo cambia en Perfil con un código",
                      "email_readonly")
    if panel_access is False and user is None:
        raise Invalid("Esa persona no tiene acceso al panel", "no_panel_access")
    if role is not None and user is None and email is None:
        raise Invalid("Para darle un rol a una persona, dale acceso al panel con su email", "access_required")
    if user is not None and user.id == p.id:
        if panel_access is False:
            raise Invalid("No podés quitarte tu propio acceso al panel", "own_access")
    new_user = None
    if email is not None:
        if panel_access is False:
            raise Invalid("No se puede dar acceso y quitarlo en el mismo pedido", "invalid_access")
        _invite_limit(member.client_id)
        new_user = team_access.give_access(db, member, str(email), role)
        user = new_user
    if user is not None:
        final_role = role if role is not None else user.client_role
        if panel_access is True and not user.active:
            user.active = True
        if panel_access is False and user.active:
            team_access.check_keeps_admin(db, user, client_role=final_role, active=False)
            user.active = False
            user.session_version += 1
        if role is not None and role != user.client_role:
            team_access.check_keeps_admin(db, user, client_role=role, active=user.active)
            user.client_role = role
    handoff.update_member(db, member, **changes)
    db.commit()
    invite = None
    if new_user is not None:
        result = notify.invite(new_user, db.get(Client, member.client_id))
        invite = InviteOut(email=new_user.email, status=result.status, error=result.error)
    return TeamMemberCreatedOut(**_out(db, member).model_dump(), invite=invite)


@router.post("/team/{member_id}/ip-phone", response_model=IpPhoneCredentialsOut)
def create_ip_phone(member_id: str, p: ClientAdminPrincipal, db: DB):
    """Crea o regenera el teléfono IP de una persona: un equipo que se registra en nuestro Asterisk y recibe las
    derivaciones sin pasar por Anura (docs/features/TELEFONOS_IP.md). Devuelve los datos para cargar en el equipo
    **una sola vez**: la clave no se guarda. Regenerarla deja el teléfono fuera de línea hasta recargarla."""
    _require_panel(p)
    member = handoff.get_member(db, scoped_client_id(p, None), member_id)
    password = ip_phones.provision(member)
    db.commit()
    ip_phones.sync_accounts(db)
    return ip_phones.connection(member.ip_phone_user, password)


@router.delete("/team/{member_id}/ip-phone", status_code=204)
def delete_ip_phone(member_id: str, p: ClientAdminPrincipal, db: DB):
    """Quita el teléfono IP de una persona. Si no le queda celular ni acceso al panel, 422 `no_destination`."""
    _require_panel(p)
    member = handoff.get_member(db, scoped_client_id(p, None), member_id)
    if not member.ip_phone_user:
        raise Invalid("La persona no tiene teléfono IP", "no_ip_phone")
    if not member.phone and not member.user_id:
        raise Invalid("La persona quedaría sin teléfono ni acceso al panel", "no_destination")
    ip_phones.remove(member)
    db.commit()
    ip_phones.sync_accounts(db)


@router.post("/team/{member_id}/invite", response_model=InviteOut)
def invite_member(member_id: str, p: ClientAdminPrincipal, db: DB):
    """Reenvía la invitación para crear la clave (usuario activo del panel)."""
    _require_panel(p)
    member = handoff.get_member(db, scoped_client_id(p, None), member_id)
    user = db.get(User, member.user_id) if member.user_id else None
    if user is None or not user.active:
        raise Invalid("Solo se invita a una persona con acceso al panel activo", "invalid_user")
    _invite_limit(member.client_id)
    result = notify.invite(user, db.get(Client, member.client_id))
    return InviteOut(email=user.email, status=result.status, error=result.error)


@router.delete("/team/{member_id}", status_code=204)
def delete_member(member_id: str, p: ClientAdminPrincipal, db: DB):
    """Saca a la persona. Si tiene usuario, borra también su acceso (las llamadas viejas quedan sin usuario);
    para conservarlo, quitale el acceso con `panel_access: false`."""
    member = handoff.get_member(db, scoped_client_id(p, None), member_id)
    user = db.get(User, member.user_id) if member.user_id else None
    if user is not None:
        _require_panel(p)
        if user.id == p.id:
            raise Invalid("No podés borrarte a vos mismo del equipo", "own_member")
        team_access.check_keeps_admin(db, user, client_role=None, active=False)
        handoff.delete_member_and_user(db, member)
    else:
        handoff.delete_member(db, member)
    db.commit()
    ip_phones.sync_accounts(db)


# ---------- areas ----------

@router.get("/handoff-areas/defaults", response_model=HandoffDefaultsOut)
def area_defaults(p: CurrentPrincipal):
    """Los mensajes por defecto de un área y las variables que aceptan. También aceptan las variables que trae
    la herramienta de «Antes de la conversación» del agente, por su nombre (`{{nota_operador}}`). `team_texts` son
    los textos sugeridos para las cuentas de WhatsApp por QR, por momento."""
    return HandoffDefaultsOut(messages=handoff.DEFAULT_MESSAGES,
                              variables=["area", "persona", "cliente", "resumen", "horario", "nombre"],
                              pre_accept_messages=list(handoff.PRE_ACCEPT_MESSAGES),
                              pre_accept_variables=list(handoff.PRE_ACCEPT_VARIABLES),
                              team_texts=handoff.TEAM_TEXTS)


@router.get("/hold-music", response_model=HoldMusicOut)
def hold_music(p: CurrentPrincipal):
    """Temas de música de espera para la derivación (`handoff.hold_music.track` del agente)."""
    return HoldMusicOut(tracks=handoff.hold_tracks())


@router.get("/handoff-areas", response_model=list[HandoffAreaOut])
def list_areas(p: CurrentPrincipal, db: DB, client_id: str | None = None):
    areas = handoff.list_areas(db, scoped_client_id(p, client_id))
    usage = handoff.areas_usage(db, areas)
    return [_area_out(db, a, usage[a.id]) for a in areas]


@router.post("/handoff-areas", response_model=HandoffAreaOut, status_code=201)
def create_area(body: HandoffAreaIn, p: ClientAdminPrincipal, db: DB, client_id: str | None = None):
    """Crea un área de derivación: a quién se llama, en qué orden y horario, qué dice el agente, a qué área
    pasa fuera de horario o si nadie acepta (otra área o una persona), y si solo avisa por WhatsApp (`delivery`)."""
    data = body.model_dump(mode="json")
    client = _client(db, p, client_id)
    _check_whatsapp_templates(db, client.id, None, data.get("whatsapp"))
    area = handoff.create_area(db, client.id, **data)
    db.commit()
    return _area_out(db, area)


@router.get("/handoff-areas/{area_id}", response_model=HandoffAreaOut)
def get_area(area_id: str, p: CurrentPrincipal, db: DB):
    return _area_out(db, handoff.get_area(db, scoped_client_id(p, None), area_id))


@router.patch("/handoff-areas/{area_id}", response_model=HandoffAreaOut)
def update_area(area_id: str, body: HandoffAreaPatch, p: ClientAdminPrincipal, db: DB):
    """Cambia un área. `schedule: null` la deja atendiendo siempre; `member_ids` reemplaza la lista;
    `after_hours_area_id`, `no_answer_area_id`, `no_answer_member_id` y `whatsapp` en null quitan la ruta, la
    persona de «si nadie atiende» o las plantillas. `no_answer_area_id` y `no_answer_member_id` son excluyentes."""
    area = handoff.get_area(db, scoped_client_id(p, None), area_id)
    changes = body.model_dump(mode="json", exclude_unset=True)
    _check_whatsapp_templates(db, area.client_id, area.whatsapp, changes.get("whatsapp"))
    handoff.update_area(db, area, **changes)
    db.commit()
    return _area_out(db, area)


@router.delete("/handoff-areas/{area_id}", status_code=204)
def delete_area(area_id: str, p: ClientAdminPrincipal, db: DB):
    handoff.delete_area(db, handoff.get_area(db, scoped_client_id(p, None), area_id))
    db.commit()


# ---------- eventos ----------

@router.get("/events", response_model=list[EventOut])
def list_events(p: CurrentPrincipal, db: DB, client_id: str | None = None, conversation_id: str | None = None,
                type: Annotated[list[str] | None, Query(description='Tipos exactos o prefijos ("handoff.")')] = None,
                since: datetime.datetime | None = None, until: datetime.datetime | None = None,
                after_id: Annotated[int | None, Query(description="Cursor: el último id leído")] = None,
                limit: Annotated[int, Query(ge=1, le=1000)] = 100):
    """Eventos en orden de llegada: llamadas (timbre, atención, fin), derivaciones y esperas. Para leer
    lo nuevo, repetir con `after_id` = el último id recibido."""
    def naive(d: datetime.datetime | None):
        return d.astimezone(datetime.UTC).replace(tzinfo=None) if d and d.tzinfo else d
    return events_service.list_events(db, scoped_client_id(p, client_id), conversation_id=conversation_id,
                                      types=type, since=naive(since), until=naive(until), after_id=after_id,
                                      limit=limit)
