"""Acceso a wa_accounts, wa_threads y wa_messages (modelos en app/models/whatsapp.py).

Funciones sincronicas con la Session del que llama; el commit lo hace el que llama,
salvo record_inbound (el dedupe necesita el commit para valer).
"""
import datetime
import re

from sqlalchemy import event, inspect, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import settings
from ..db import utcnow
from ..models import Agent, Client, WaAccount, WaAccountStatusLog, WaMediaUpload, WaMessage, WaThread
from ..models._common import new_id
from ..services import limits, wa_routing
from ..services.errors import Conflict, Invalid, NotFound
from . import crypto

# Estados de un saliente: nunca retrocede (los statuses llegan fuera de orden); failed gana.
OUT_RANK = {"sent": 1, "delivered": 2, "read": 3}
ACCOUNT_FIELDS = ("agent_id", "display_phone_number", "name", "access_token", "active", "waba_id",
                  "attendance", "show_owner_messages", "answer_calls")
ACCOUNT_STATUSES = ("connected", "pending", "disconnected")
# Cache del media_id de Meta para medios subidos: Meta lo guarda un tiempo acotado y se renueva subiendo de nuevo.
MEDIA_UPLOAD_DAYS = 25


# --- Cuentas ---

STATUS_LOG_FIELDS = ("status", "quality_rating", "messaging_limit")


@event.listens_for(Session, "before_flush")
def _log_account_status(s: Session, _ctx, _instances) -> None:
    """Historial de estado, calidad y limite de las cuentas (wa_account_status_log, docs/features/REPORTES.md): una
    fila al crear la cuenta y otra cada vez que cambia alguno de los tres, venga de donde venga (webhook de Meta,
    chequeo, conexion o la API)."""
    for obj in [*s.new, *s.dirty]:
        if not isinstance(obj, WaAccount):
            continue
        if obj in s.new:
            obj.id = obj.id or new_id()
        else:
            state = inspect(obj)
            if not any(state.attrs[f].history.has_changes() for f in STATUS_LOG_FIELDS):
                continue
        s.add(WaAccountStatusLog(account_id=obj.id, status=obj.status or "connected",
                                 quality_rating=obj.quality_rating, messaging_limit=obj.messaging_limit, at=utcnow()))


# Una cuenta archivada no existe para la operacion: estas funciones la ignoran. El historial (Mensajes, reportes,
# campañas) la lee con db.get o un join.
LIVE = WaAccount.archived_at.is_(None)


def list_accounts(s: Session, client_id: str | None = None) -> list[WaAccount]:
    q = select(WaAccount).where(LIVE).order_by(WaAccount.created_at)
    if client_id is not None:
        q = q.where(WaAccount.client_id == client_id)
    return list(s.scalars(q))


def get_account(s: Session, account_id: str) -> WaAccount | None:
    account = s.get(WaAccount, account_id)
    return account if account is not None and account.archived_at is None else None


def account_by_pnid(s: Session, phone_number_id: str) -> WaAccount | None:
    """La cuenta no archivada con ese phone_number_id (a lo sumo una: indice unico parcial). Por aca pasa el ruteo
    de cada entrante: nunca devuelve una archivada, que puede compartir el numero con la viva de otro cliente."""
    return s.scalar(select(WaAccount).where(WaAccount.phone_number_id == phone_number_id, LIVE))


def accounts_by_waba(s: Session, waba_id: str) -> list[WaAccount]:
    return list(s.scalars(select(WaAccount).where(WaAccount.waba_id == waba_id, LIVE)))


def archived_pin(s: Session, phone_number_id: str, client_id: str) -> str | None:
    """El PIN de dos pasos de la ultima cuenta archivada del mismo cliente con ese numero (para volver a registrarlo
    con el PIN que ya tiene). Nunca el de otro cliente."""
    account = s.scalar(select(WaAccount).where(
        WaAccount.phone_number_id == phone_number_id, WaAccount.client_id == client_id,
        WaAccount.archived_at.is_not(None), WaAccount.pin_enc.is_not(None))
        .order_by(WaAccount.archived_at.desc()).limit(1))
    return pin_for(account) if account is not None else None


def digits(value: str | None) -> str:
    return re.sub(r"\D", "", value or "")


def check_agent(s: Session, client_id: str, agent_id: str) -> None:
    agent = s.get(Agent, agent_id)
    if agent is None or agent.client_id != client_id:
        raise NotFound("Agente inexistente para este cliente")
    if agent.archived_at is not None:
        raise Invalid("El agente esta archivado")


def number_in_use(s: Session, number: str | None, exclude_id: str | None = None) -> WaAccount | None:
    """La cuenta activa (de cualquier cliente y source) con el mismo numero visible, comparando sin el 9
    argentino: Meta puede darlo con 9 y el jid de Baileys sin el (o al reves)."""
    target = digits(number)
    if not target:
        return None
    for other in s.scalars(select(WaAccount).where(WaAccount.active.is_(True))):
        if other.id != exclude_id and wa_routing.same_number(other.display_phone_number, target):
            return other
    return None


def check_number_free(s: Session, number: str | None, exclude_id: str | None = None) -> None:
    """409 numero_en_qr si una cuenta QR activa ya tiene este numero visible (alta oficial y manual)."""
    other = number_in_use(s, number, exclude_id)
    if other is not None and other.source == "qr":
        raise Conflict("Ese número ya está conectado con WhatsApp por QR (no oficial): desactivalo antes de "
                       "conectarlo con la API de Meta", "numero_en_qr")


def create_account(s: Session, *, client_id: str, agent_id: str, phone_number_id: str, waba_id: str,
                   display_phone_number: str, name: str = "", access_token: str | None = None,
                   **extra) -> WaAccount:
    """Alta. access_token en claro: se guarda cifrado (TokenKeyMissing sin WA_TOKEN_KEY).
    extra: columnas de la fase 2 (status, source, business_id, connected_by, ...)."""
    if s.get(Client, client_id) is None:
        raise NotFound("Cliente inexistente")
    limits.check_whatsapp(s, client_id)
    check_agent(s, client_id, agent_id)
    phone_number_id = phone_number_id.strip()
    if extra.get("source") == "qr":
        if not re.fullmatch(r"qr[0-9a-f]{30}", phone_number_id):
            raise Invalid("phone_number_id: sesion QR invalida")
    elif not re.fullmatch(r"\d{1,32}", phone_number_id):
        raise Invalid("phone_number_id: solo digitos (el ID del numero en Meta)")
    if account_by_pnid(s, phone_number_id) is not None:
        raise Conflict(f"El numero {phone_number_id} ya esta conectado")
    check_number_free(s, display_phone_number)
    account = WaAccount(client_id=client_id, agent_id=agent_id, phone_number_id=phone_number_id,
                        waba_id=waba_id.strip(), display_phone_number=display_phone_number.strip(),
                        name=name, access_token=crypto.encrypt(access_token) if access_token else None,
                        active=True, **extra)
    s.add(account)
    s.flush()
    return account


def update_account(s: Session, account: WaAccount, **changes) -> WaAccount:
    unknown = set(changes) - set(ACCOUNT_FIELDS)
    if unknown:
        raise Invalid(f"Campos no editables: {', '.join(sorted(unknown))}")
    if "agent_id" in changes and changes["agent_id"] != account.agent_id:
        check_agent(s, account.client_id, changes["agent_id"])
    if "access_token" in changes:
        # "" lo borra: vuelve al token global. Si no, se cifra.
        changes["access_token"] = crypto.encrypt(changes["access_token"]) if changes["access_token"] else None
    for key, value in changes.items():
        setattr(account, key, value)
    s.flush()
    return account


def mark_status(s: Session, account: WaAccount, status: str, reason: str | None = None) -> None:
    """Cambia el estado de la conexion (visible en la UI). Sin cambio, no toca la fecha."""
    if status not in ACCOUNT_STATUSES:
        raise ValueError(f"estado invalido: {status}")
    reason = reason[:255] if reason else None
    if account.status != status or account.status_reason != reason or account.status_changed_at is None:
        account.status, account.status_reason, account.status_changed_at = status, reason, utcnow()
    s.flush()


def has_own_token(account: WaAccount) -> bool:
    return bool(account.access_token)


def token_for(account: WaAccount) -> str:
    """El token de la cuenta (descifrado) o el del system user. TokenKeyMissing si hay
    uno cifrado y WA_TOKEN_KEY no esta o no lo descifra. Archivada: "" (Meta da 401; nunca sale con el nuestro)."""
    if account.archived_at is not None:
        return ""
    return crypto.decrypt(account.access_token) or settings.wa_access_token


def pin_for(account: WaAccount) -> str | None:
    return crypto.decrypt(account.pin_enc)


# --- Hilos ---

def open_thread(s: Session, account_id: str, wa_id: str) -> WaThread | None:
    """El hilo sin cerrar con este contacto (a lo sumo uno a la vez: lo cierra el que lo da
    por vencido antes de abrir otro). No mira cuanto hace del ultimo mensaje: eso depende de
    la ventana de contexto temporal del agente que lo abrio (Workflow.wa_session_minutes, o el
    default global si no la fijo), que resuelve el que llama."""
    return s.scalar(
        select(WaThread)
        .where(WaThread.account_id == account_id, WaThread.wa_id == wa_id,
               WaThread.closed_at.is_(None))
        .order_by(WaThread.created_at.desc()).limit(1))


def last_thread(s: Session, account_id: str, wa_id: str) -> WaThread | None:
    """La ultima conversacion con este contacto, cualquiera sea su estado."""
    return s.scalar(select(WaThread).where(WaThread.account_id == account_id, WaThread.wa_id == wa_id)
                    .order_by(WaThread.created_at.desc()).limit(1))


def add_thread(s: Session, *, conversation_id: str, account: WaAccount, wa_id: str,
               contact_name: str | None, client_id: str | None = None) -> WaThread:
    """client_id: el de la conversacion (el de un operador); sin pasarlo, el del numero."""
    now = utcnow()
    thread = WaThread(conversation_id=conversation_id, account_id=account.id,
                      client_id=client_id or account.client_id,
                      wa_id=wa_id, contact_name=(contact_name or None) and contact_name[:128],
                      last_user_at=now, created_at=now)
    s.add(thread)
    s.flush()
    return thread


def close_thread(s: Session, thread: WaThread) -> None:
    """La conversacion termino (cerrada desde el dashboard, tope de turnos o vencida): no se
    retoma, y el proximo mensaje del contacto empieza otra, con la version vigente del agente.
    Quien la cierra llama a engine.finish, como el corte de una llamada."""
    thread.closed_at = thread.closed_at or utcnow()


def open_threads(s: Session) -> list[WaThread]:
    """Todos los hilos sin cerrar (sweep): el que llama decide cuales vencieron, agente por
    agente."""
    return list(s.scalars(select(WaThread).where(WaThread.closed_at.is_(None))))


def touch_thread(s: Session, conversation_id: str, at: datetime.datetime) -> None:
    thread = s.get(WaThread, conversation_id)
    if thread is not None and (thread.last_user_at is None or at > thread.last_user_at):
        thread.last_user_at = at


# --- Mensajes ---

VALUE_MAX = 1024     # largo de cada valor guardado en wa_messages.detail
BODY_MAX = 4096      # largo del texto libre


def clip_detail(detail: dict | None) -> dict | None:
    """El `detail` de un mensaje con cada valor y el `body` cortados (lo usan los envios y la migracion 0068)."""
    if not detail:
        return None
    out = dict(detail)
    for key, value in out.items():
        if key == "body" and isinstance(value, str):
            out[key] = value[:BODY_MAX]
        elif isinstance(value, str):
            out[key] = value[:VALUE_MAX]
    tpl = out.get("template")
    if isinstance(tpl, dict):
        tpl = dict(tpl)
        tpl["params"] = [{**p, "value": str(p.get("value", ""))[:VALUE_MAX]} for p in tpl.get("params") or []]
        out["template"] = tpl
    return out


def _account_client(s: Session, account_id: str | None) -> str | None:
    account = s.get(WaAccount, account_id) if account_id else None
    return account.client_id if account else None


def record_inbound(s: Session, *, wamid: str, account_id: str | None, wa_id: str, type: str,
                   meta_ts: datetime.datetime | None) -> bool:
    """Registra el entrante y hace commit. False si el wamid ya estaba: Meta reenvia."""
    s.add(WaMessage(wamid=wamid, account_id=account_id, client_id=_account_client(s, account_id), direction="in",
                    wa_id=wa_id, type=type, status="received", meta_ts=meta_ts))
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        return False
    return True


def record_echo(s: Session, *, wamid: str, account_id: str | None, wa_id: str, type: str,
                meta_ts: datetime.datetime | None) -> bool:
    """Registra el eco del dueno (coexistencia) como saliente origin='app' y hace commit (dedupe). False si ya era
    un eco: Meta reenvia. Si el wamid ya estaba como 'other' porque un status llego antes, se completa y sigue."""
    msg = s.scalar(select(WaMessage).where(WaMessage.wamid == wamid))
    if msg is None:
        s.add(WaMessage(wamid=wamid, account_id=account_id, direction="out", origin="app", wa_id=wa_id, type=type,
                        status="sent", meta_ts=meta_ts))
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            return False
        return True
    if msg.origin == "app" or msg.direction != "out" or msg.type != "other":
        return False     # ya era un eco, o un envio nuestro: no se pisa
    msg.origin = "app"
    msg.account_id = msg.account_id or account_id
    msg.wa_id = msg.wa_id or wa_id
    msg.type = type
    if meta_ts is not None:
        msg.meta_ts = meta_ts
    s.commit()
    return True


def set_conversation(s: Session, wamid: str, conversation_id: str) -> None:
    msg = s.scalar(select(WaMessage).where(WaMessage.wamid == wamid, WaMessage.direction == "out"))
    if msg is not None and msg.conversation_id is None:
        msg.conversation_id = conversation_id


def set_inbound(s: Session, wamids: list[str], *, status: str, conversation_id: str | None = None) -> None:
    if not wamids:
        return
    for msg in s.scalars(select(WaMessage).where(WaMessage.wamid.in_(wamids), WaMessage.direction == "in")):
        msg.status = status
        if conversation_id is not None:
            msg.conversation_id = conversation_id


def _advance(current: str, new: str) -> str:
    if current == "failed" or new == "failed":
        return "failed"
    return new if OUT_RANK.get(new, 0) > OUT_RANK.get(current, 0) else current


def record_outbound(s: Session, *, wamid: str | None, account_id: str | None, conversation_id: str | None,
                    wa_id: str, type: str, status: str = "sent", error: dict | None = None,
                    client_id: str | None = None, detail: dict | None = None) -> WaMessage:
    """Upsert por wamid: si un status llego antes que la respuesta de send_text, la fila
    ya existe; se completa (cliente y detalle solo si estaban vacios) y se conserva el estado mas avanzado.
    Sin `client_id`, el de la cuenta."""
    msg = s.scalar(select(WaMessage).where(WaMessage.wamid == wamid)) if wamid else None
    client_id = client_id or _account_client(s, account_id)
    detail = clip_detail(detail)
    if msg is None:
        msg = WaMessage(wamid=wamid, account_id=account_id, client_id=client_id, conversation_id=conversation_id,
                        direction="out", wa_id=wa_id, type=type, status=status, error=error, detail=detail)
        s.add(msg)
    else:
        msg.conversation_id = msg.conversation_id or conversation_id
        msg.account_id = msg.account_id or account_id
        msg.client_id = msg.client_id or client_id
        msg.detail = msg.detail or detail
        msg.type = type
        msg.status = _advance(msg.status, status)
        msg.error = msg.error or error
    s.flush()
    return msg


def record_not_sent(s: Session, *, client_id: str, account_id: str | None, wa_id: str, type: str,
                    conversation_id: str | None, reason: str, detail: dict | None = None) -> WaMessage:
    """Un envio que fallo antes de llegar a Meta: sin wamid, estado `not_sent` (no cuenta como `failed` de Meta)."""
    msg = WaMessage(wamid=None, account_id=account_id, client_id=client_id, conversation_id=conversation_id,
                    direction="out", wa_id=wa_id or "", type=type, status="not_sent", error={"reason": reason},
                    detail=clip_detail(detail))
    s.add(msg)
    s.flush()
    return msg


def record_media_upload(s: Session, account_id: str, sha256: str, media_id: str) -> None:
    """Guarda o renueva el media_id de Meta del medio subido para la cuenta (cache de 25 dias; sin commit)."""
    row = s.get(WaMediaUpload, (account_id, sha256))
    if row is None:
        s.add(WaMediaUpload(account_id=account_id, sha256=sha256, media_id=media_id, uploaded_at=utcnow()))
    else:
        row.media_id = media_id
        row.uploaded_at = utcnow()


def cached_media_id(s: Session, account_id: str, sha256: str,
                    now: datetime.datetime | None = None) -> str | None:
    """media_id de la subida previa si tiene menos de 25 dias; None si no hay o vencio."""
    now = now or utcnow()
    row = s.get(WaMediaUpload, (account_id, sha256))
    if row is None or row.uploaded_at <= now - datetime.timedelta(days=MEDIA_UPLOAD_DAYS):
        return None
    return row.media_id


def drop_media_upload(s: Session, account_id: str, sha256: str) -> None:
    """Borra la fila de la cache (p. ej. si Meta ya no tiene ese media_id; sin commit)."""
    row = s.get(WaMediaUpload, (account_id, sha256))
    if row is not None:
        s.delete(row)


QR_WAMID_RE = re.compile(r"^qr[0-9a-f]{30}:")


def apply_status(s: Session, *, wamid: str, status: str, error: dict | None,
                 meta_ts: datetime.datetime | None, account_id: str | None, wa_id: str) -> None:
    """Webhook statuses (sent/delivered/read/failed) de un saliente."""
    msg = s.scalar(select(WaMessage).where(WaMessage.wamid == wamid))
    if msg is None:
        if QR_WAMID_RE.match(wamid):
            return      # por QR el sidecar solo reenvia estados de lo que mandamos: sin fila no hay nada que actualizar
        # Llego antes que la respuesta de send_text, o es de un envio fuera de la app (scripts/wa.py).
        s.add(WaMessage(wamid=wamid, account_id=account_id, client_id=_account_client(s, account_id),
                        direction="out", wa_id=wa_id, type="other",
                        status=status, error=error if status == "failed" else None, meta_ts=meta_ts))
        return
    msg.status = _advance(msg.status, status)
    if status == "failed":
        msg.error = error
    if meta_ts is not None:
        msg.meta_ts = meta_ts
