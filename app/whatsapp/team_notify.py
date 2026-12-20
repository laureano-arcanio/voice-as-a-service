"""Plantillas o textos de WhatsApp al equipo del cliente: aviso de un area, rotacion y complemento de una llamada.

Se usa desde `agent` y desde `app`. Nada de esto lanza: quien deriva sigue con la cadena aunque el aviso falle, y
cada resultado queda en wa_messages (type team_notice) y en eventos (handoff.whatsapp_sent o handoff.whatsapp_failed).
Sin telefonos ni textos en los logs ni en los eventos.
"""
import asyncio
import datetime
import logging
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..db import utcnow
from ..models import Client, HandoffArea, TeamMember, WaAccount, WaMessage
from ..services import events, handoff, limits, wa_routing
from ..services.errors import QuotaExceeded
from . import store
from .channel import Channel, QrFactory, capabilities, for_account
from .crypto import TokenKeyMissing
from .graph import GraphClient, GraphError

logger = logging.getLogger(__name__)

TEAM_TYPES = ("team_notice", "team_relay")
# Lo que salio de verdad: `failed` lo rechazo Meta y `not_sent` ni llego.
SENT_STATUSES = ("sent", "delivered", "read")
# Un telefono real tiene al menos 8 digitos; lo demas es un caller oculto o un identificador.
MIN_PHONE_DIGITS = 8
# No dependen de la persona: probar con la siguiente solo repetiria la falla.
ACCOUNT_REASONS = frozenset({"no_template", "account_missing", "account_other_client", "account_inactive",
                             "account_disconnected", "account_is_qr", "template_unsupported", "client_inactive",
                             "whatsapp_not_in_plan", "whatsapp_qr_not_in_plan", "token_key_missing", "token_rejected",
                             "send_limit", "not_connected", "channel_unavailable"})

# Tope total de un envio (graph.py da 15 s por operacion mas 5 de conexion): tiene que ser menor al lease de la rotacion,
# para que un paso vencido signifique que el proceso murio y no que el envio sigue en curso. Sin medir.
SEND_DEADLINE = 20.0

GraphFactory = Callable[[str], GraphClient]
Result = tuple[bool, str | None, dict | None]
# Antes de cada persona de un aviso. False: este camino ya no es dueño del paso y no envia nada mas.
BeforeSend = Callable[[], bool]


class _Refused(Exception):
    """No se puede enviar: la comprobacion previa no paso."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Notice:
    """Resultado de notify_area."""
    ok: bool
    member_id: str | None = None
    wamid: str | None = None
    error: dict | None = None


def _clean(value) -> str:
    """Meta rechaza saltos de linea, tabs y varios espacios seguidos en un parametro, y tambien uno vacio."""
    return " ".join(str(value).split()) or "-" if value is not None else "-"


def _params(template_cfg: dict, values: dict) -> list[str]:
    """Los parametros de la plantilla, por posicion."""
    out = []
    for name in template_cfg.get("params") or []:
        value = values.get(name)
        if name == "cliente" and len(wa_routing.digits(str(value or ""))) < MIN_PHONE_DIGITS:
            value = None
        out.append(_clean(value))
    return out


def detail(purpose: str, area: HandoffArea | None, member: TeamMember | None, template_cfg: dict | None = None,
           params: list[str] | None = None, body: str | None = None) -> dict:
    """El `detail` de un envio al equipo, con los nombres de hoy (sobreviven a que borren al area o a la persona).
    Con `body` (texto por QR) en lugar de la plantilla."""
    out: dict = {"purpose": purpose}
    if area is not None:
        out.update(area_id=area.id, area_name=area.name)
    if member is not None:
        out.update(team_member_id=member.id, person_name=member.name)
    if body is not None:
        out["body"] = body
    elif template_cfg and template_cfg.get("name"):
        names = template_cfg.get("params") or []
        values = params or []
        out["template"] = {"name": template_cfg["name"], "language": template_cfg.get("language") or "es_AR",
                           "params": [{"name": names[i] if i < len(names) else None, "value": v}
                                      for i, v in enumerate(values)]}
    return out


def _text_body(template_cfg: dict, values: dict) -> str:
    """El texto de un momento por QR, con las variables y la misma regla de `cliente` que `_params`: `-` si no hay
    telefono (caller oculto o identificador)."""
    names = {k: "" if v is None else v for k, v in values.items()}
    if len(wa_routing.digits(str(names.get("cliente") or ""))) < MIN_PHONE_DIGITS:
        names["cliente"] = "-"
    return handoff.render_text(str(template_cfg.get("text") or ""), **names)


def _check_account(s: Session, client_id: str, area: HandoffArea, member: TeamMember,
                   template_cfg: dict | None) -> WaAccount:
    """La cuenta por la que se envia, siempre del cliente de la derivacion. _Refused si no se puede."""
    if area.client_id != client_id or member.client_id != client_id:
        raise _Refused("other_client")
    if not template_cfg or not (template_cfg.get("name") or template_cfg.get("text")):
        raise _Refused("no_template")
    account_id = (area.whatsapp or {}).get("account_id")
    account = s.get(WaAccount, account_id) if account_id else None
    if account is None:
        raise _Refused("account_missing")
    if account.client_id != client_id:
        raise _Refused("account_other_client")
    caps = capabilities(account.source)
    if not caps.templates:
        if template_cfg.get("name") or not template_cfg.get("text"):
            raise _Refused("account_is_qr")
    elif template_cfg.get("text"):
        raise _Refused("template_unsupported")
    if not account.active:
        raise _Refused("account_inactive")
    if account.status != "connected":
        raise _Refused("account_disconnected")
    client = s.get(Client, client_id)
    if client is None or not client.active:
        raise _Refused("client_inactive")
    try:
        limits.check_whatsapp(s, client_id)
    except QuotaExceeded:
        raise _Refused("whatsapp_not_in_plan") from None
    # Mismo chequeo del plan que service.block_reason para una cuenta QR.
    if not caps.templates and limits.effective_limits(s, client).max_wa_qr_accounts == 0:
        raise _Refused("whatsapp_qr_not_in_plan")
    if not member.whatsapp_notify:
        raise _Refused("member_not_notified")
    if not wa_routing.digits(member.phone):
        raise _Refused("member_without_phone")
    return account


def _record_failure(sessions: sessionmaker[Session], client_id: str, area_id: str | None, member_id: str | None,
                    conversation_id: str | None, error: dict, template: str | None = None,
                    account_id: str | None = None, wa_id: str | None = None, disconnect: bool = False,
                    detail: dict | None = None, not_sent: bool = False) -> None:
    """La falla queda en eventos y, si llego a Meta, en wa_messages (failed). `not_sent`: fallo antes de Meta, fila
    propia sin wamid. Sin ninguno de los dos no se crea fila (meta_failed: ya existe). Si la base falla, solo el log."""
    try:
        with sessions() as s:
            if account_id and wa_id:
                store.record_outbound(s, wamid=None, account_id=account_id, conversation_id=conversation_id,
                                      wa_id=wa_id, type="team_notice", status="failed", client_id=client_id,
                                      detail=detail, error={k: error.get(k) for k in ("code", "subcode", "message")})
            elif not_sent:
                store.record_not_sent(s, client_id=client_id, account_id=account_id, wa_id=wa_id or "",
                                      type="team_notice", conversation_id=conversation_id,
                                      reason=error.get("reason") or "internal", detail=detail)
            if disconnect:
                account = s.get(WaAccount, account_id)
                if account is not None and account.status != "disconnected":
                    store.mark_status(s, account, "disconnected", f"token_invalid code={error.get('code')}")
            events.record(s, client_id, "handoff.whatsapp_failed", conversation_id=conversation_id, area_id=area_id,
                          team_member_id=member_id, reason=error.get("reason"), code=error.get("code"),
                          subcode=error.get("subcode"), template=template)
            s.commit()
    except Exception:
        logger.exception("wa: no se pudo registrar la falla de un aviso client=%s area=%s", client_id, area_id)


def _default_graph(token: str) -> GraphClient:
    return GraphClient(token, version=settings.wa_graph_version)


async def send(sessions: sessionmaker[Session], client_id: str, area: HandoffArea, member: TeamMember,
               template_cfg: dict | None, values: dict, conversation_id: str | None,
               *, graph_factory: GraphFactory | None = None, qr_factory: QrFactory | None = None,
               purpose: str = "aviso") -> Result:
    """Envia una plantilla o un texto a una persona del area, por la cuenta del area. (ok, wamid, error); error es
    {"reason", "code", "subcode", "message"}. area y member: filas ya leidas, pueden venir de una sesion cerrada.
    Si sale, handoff.whatsapp_sent; si no, handoff.whatsapp_failed. Nunca lanza."""
    area_id = member_id = None
    account_id = wa_id = None
    info = {"purpose": purpose}
    try:
        area_id, member_id = area.id, member.id
        names = {**values, "area": area.name, "persona": member.name}
        if handoff.template_uses(template_cfg, "horario") and not names.get("horario"):
            names["horario"] = handoff.describe_schedule(area.schedule)
        wa_id = wa_routing.digits(member.phone)
        body = (_text_body(template_cfg, names)
                if isinstance(template_cfg, dict) and template_cfg.get("text") is not None else None)
        info = detail(purpose, area, member, body=body) if body is not None else detail(purpose, area, member,
                                                                                       template_cfg)
        with sessions() as s:
            account = _check_account(s, client_id, area, member, template_cfg)
            source = account.source
            token = store.token_for(account)
            account_id, pnid, own_token = account.id, account.phone_number_id, store.has_own_token(account)
        params = None
        if body is None:
            params = _params(template_cfg, names)
            info = detail(purpose, area, member, template_cfg, params)
    except _Refused as e:
        error = {"reason": e.reason}
    except TokenKeyMissing:
        logger.error("wa: no se puede descifrar el token de la cuenta (WA_TOKEN_KEY) client=%s", client_id)
        error = {"reason": "token_key_missing"}
    except Exception:
        logger.exception("wa: fallo al preparar un aviso client=%s area=%s", client_id, area_id)
        error = {"reason": "internal"}
    else:
        return await _deliver(sessions, client_id, area_id, member_id, template_cfg, params, body, conversation_id,
                              account_id, pnid, source, token, own_token, wa_id, graph_factory, qr_factory, info)
    _record_failure(sessions, client_id, area_id, member_id, conversation_id, error,
                    template=(template_cfg or {}).get("name"), wa_id=wa_id or wa_routing.digits(member.phone) or None,
                    detail=info, not_sent=True)
    return False, None, error


async def _deliver(sessions: sessionmaker[Session], client_id: str, area_id: str, member_id: str, template_cfg: dict,
                   params: list[str] | None, body: str | None, conversation_id: str | None, account_id: str,
                   pnid: str, source: str, token: str, own_token: bool, wa_id: str, graph_factory: GraphFactory | None,
                   qr_factory: QrFactory | None, info: dict | None = None) -> Result:
    name = template_cfg.get("name")
    channel = None
    owned = False
    try:
        owned = (qr_factory if not capabilities(source).templates else graph_factory) is None
        channel = for_account(source, pnid, token, graph_factory or _default_graph, qr_factory)
        async with asyncio.timeout(SEND_DEADLINE):
            if body is not None:
                wamid = await channel.send_text(wa_id, body)
            else:
                wamid = await channel.send_template(wa_id, name, template_cfg.get("language") or "es_AR", params)
    except GraphError as e:
        logger.warning("wa: aviso al equipo no enviado pnid=%s code=%s subcode=%s", pnid, e.code, e.subcode)
        reason = "meta_rejected"
        if channel is not None:
            reason = channel.account_reason(e) or "meta_rejected"
        elif e.is_auth_error:
            reason = "token_rejected"
        error = {"reason": reason, "code": e.code, "subcode": e.subcode, "message": e.message}
        _record_failure(sessions, client_id, area_id, member_id, conversation_id, error, template=name,
                        account_id=account_id, wa_id=wa_id, disconnect=reason == "token_rejected" and own_token,
                        detail=info)
        return False, None, error
    except Exception:
        logger.exception("wa: fallo al enviar un aviso pnid=%s", pnid)
        error = {"reason": "internal"}
        _record_failure(sessions, client_id, area_id, member_id, conversation_id, error, template=name,
                        account_id=account_id, wa_id=wa_id, detail=info)
        return False, None, error
    finally:
        if channel is not None and owned:
            await _close(channel)
    # Ya salio: un problema al registrarlo no lo convierte en falla, o el aviso le llegaria a dos.
    failed = False
    try:
        with sessions() as s:
            # Un status failed puede llegar antes que esta respuesta: la fila ya esta y no retrocede. Por eso la falla
            # va sin cuenta: crearia una segunda fila.
            failed = store.record_outbound(s, wamid=wamid, account_id=account_id, conversation_id=conversation_id,
                                           wa_id=wa_id, type="team_notice", status="sent",
                                           client_id=client_id, detail=info).status == "failed"
            if not failed:
                events.record(s, client_id, "handoff.whatsapp_sent", conversation_id=conversation_id, area_id=area_id,
                              team_member_id=member_id, template=name, wamid=wamid)
            s.commit()
    except Exception:
        logger.exception("wa: no se pudo registrar un aviso enviado pnid=%s", pnid)
    if failed:
        error = {"reason": "meta_failed"}
        _record_failure(sessions, client_id, area_id, member_id, conversation_id, error, template=name)
        return False, None, error
    return True, wamid, None


async def _close(channel: Channel) -> None:
    try:
        await channel.aclose()
    except Exception:
        logger.warning("wa: no se pudo cerrar el cliente de envio", exc_info=True)


async def notify_area(sessions: sessionmaker[Session], client_id: str, area_id: str, values: dict,
                      conversation_id: str | None, *, graph_factory: GraphFactory | None = None,
                      qr_factory: QrFactory | None = None, before_send: BeforeSend | None = None,
                      purpose: str = "aviso") -> Notice:
    """Aviso de un area delivery=whatsapp: una sola persona, la primera de los candidatos con el toggle. Si la
    rechaza el destino, prueba con la siguiente; una falla de la cuenta (ACCOUNT_REASONS) corta la lista. A quien se
    fue mientras tanto (inactivo o borrado) se lo saltea: el aviso lleva el telefono. Si no se le pudo enviar a nadie
    por eso, es no_members. Si before_send da False corta sin registrar falla: el paso es de otro. Nunca lanza, salvo
    lo que lance before_send."""
    try:
        with sessions() as s:
            area = s.get(HandoffArea, area_id)
            if area is None or area.client_id != client_id:
                area, members = None, []
            else:
                members = [m for m in handoff.candidates(s, area) if m.whatsapp_notify and m.phone]
    except Exception:
        logger.exception("wa: fallo al preparar el aviso de un area client=%s area=%s", client_id, area_id)
        error = {"reason": "internal"}
        _record_failure(sessions, client_id, None, None, conversation_id, error, not_sent=True,
                        detail=detail(purpose, None, None))
        return Notice(False, error=error)
    if area is None:
        error = {"reason": "area_missing"}
        _record_failure(sessions, client_id, None, None, conversation_id, error, not_sent=True,
                        detail=detail(purpose, None, None))
        return Notice(False, error=error)
    template_cfg = (area.whatsapp or {}).get("template")

    def notice_detail(member: TeamMember | None = None) -> dict:
        if isinstance(template_cfg, dict) and template_cfg.get("text") is not None:
            names = {**values, "area": area.name}
            if member is not None:
                names["persona"] = member.name
            return detail(purpose, area, member, body=_text_body(template_cfg, names))
        return detail(purpose, area, member, template_cfg)

    if not members:
        error = {"reason": "no_members"}
        _record_failure(sessions, client_id, area_id, None, conversation_id, error,
                        template=(template_cfg or {}).get("name"), not_sent=True, detail=notice_detail())
        return Notice(False, error=error)
    error = None
    for member in members:
        if before_send is not None and not before_send():
            return Notice(False)
        # Sin await hasta el envio. Si no se puede leer, no sale: es como un envio fallido.
        try:
            with sessions() as s:
                active = s.scalar(select(TeamMember.active).where(TeamMember.id == member.id))
        except Exception:
            logger.exception("wa: fallo al releer a una persona del aviso client=%s area=%s", client_id, area_id)
            error = {"reason": "internal"}
            _record_failure(sessions, client_id, area_id, member.id, conversation_id, error,
                            template=(template_cfg or {}).get("name"), not_sent=True,
                            wa_id=wa_routing.digits(member.phone), detail=notice_detail(member))
            continue
        if not active:
            continue
        ok, wamid, error = await send(sessions, client_id, area, member, template_cfg, values, conversation_id,
                                      graph_factory=graph_factory, qr_factory=qr_factory, purpose=purpose)
        if ok:
            _record_notified(sessions, client_id, area_id, member.id, conversation_id, wamid)
            return Notice(True, member.id, wamid)
        if error and error.get("reason") in ACCOUNT_REASONS:
            break
    if error is None:
        error = {"reason": "no_members"}
        _record_failure(sessions, client_id, area_id, None, conversation_id, error,
                        template=(template_cfg or {}).get("name"), not_sent=True, detail=notice_detail())
    return Notice(False, error=error)


def _record_notified(sessions: sessionmaker[Session], client_id: str, area_id: str, member_id: str,
                     conversation_id: str | None, wamid: str | None) -> None:
    try:
        with sessions() as s:
            area = s.get(HandoffArea, area_id)
            if area is not None:
                area.last_member_id = member_id
            events.record(s, client_id, "handoff.notified", conversation_id=conversation_id, area_id=area_id,
                          team_member_id=member_id, wamid=wamid)
            s.commit()
    except Exception:
        logger.exception("wa: no se pudo registrar un aviso enviado client=%s area=%s", client_id, area_id)


def recent_notice(s: Session, account_id: str, wa_id: str, hours: float) -> bool:
    """True si a este numero se le envio algo del equipo por esta cuenta en las ultimas `hours`. Compara en forma
    canonica: el miembro es +549..., el entrante 549... y el destino se manda sin el 9. Un envio fallido no cuenta."""
    since = utcnow() - datetime.timedelta(hours=hours)
    sent = s.scalars(select(WaMessage.wa_id).distinct().where(
        WaMessage.account_id == account_id, WaMessage.direction == "out", WaMessage.type.in_(TEAM_TYPES),
        WaMessage.status.in_(SENT_STATUSES), WaMessage.created_at >= since))
    return any(wa_routing.same_number(number, wa_id) for number in sent)
