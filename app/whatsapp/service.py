"""Del webhook al motor y de vuelta (docs/features/WHATSAPP.md).

El webhook responde 200 al instante y deja el payload aca: handle_payload solo
parsea y agenda tareas en el loop de la app. Cada mensaje: dedupe por wamid
(unique de wa_messages, antes de agendar nada), cuenta por phone_number_id,
mensajes seguidos juntados en un turno (debounce), un turno a la vez por contacto
(lock), process_turn, envio por la Graph API y registro de wamids.

Topes: WA_MAX_TURN_CHARS por turno (lo que pase se descarta) y WA_MAX_TURNS por
conversacion (despues abre otra), para no pasar el largo de contexto del LLM.

Fin de una conversacion: el motor trabaja igual que en una llamada, y el equivalente del
corte es cerrar el hilo y llamar a engine.finish (la extraccion final del clasico). Pasa al
cerrarla desde el dashboard, al llegar al tope de turnos y al vencer la ventana de contexto
temporal: WA_SESSION_HOURS global (default 1440 min = 24 hs) o, si el agente la fijo, su
propio Workflow.wa_session_minutes (_session_minutes); sin mensajes del contacto en esos
minutos, el siguiente mensaje arranca otra conversacion, sin el historial previo (sweep,
cada SWEEP_SECONDS).

Audios (audio.py): el entrante se baja, se transcribe y entra al turno como texto
marcado como nota de voz; la respuesta sale como nota de voz segun WA_AUDIO_REPLY,
y si falla el TTS, la conversion o el envio, sale en texto. Con `record_audio` en el
agente, ambos audios se graban (app/conversation/recordings.py) y se asocian a su
mensaje, como en una llamada: se escuchan en el chat del dashboard.

Eventos de la cuenta (fase 2): account_update (el cliente nos quito el acceso o Meta
dio de baja la WABA: la cuenta queda desconectada; DISABLED_UPDATE segun waba_ban_state),
phone_number_quality_update (limite de envio) y
message_template_status_update (solo log: la UI lista las plantillas en vivo). Un
token de cliente rechazado por Meta (190 o 401) tambien la desconecta y no se reintenta.

Todo en memoria del proceso (inbox, lock, debounce): supone un solo worker de
uvicorn. Un reinicio de `app`, tambien un deploy comun, pierde el mensaje que esta en
debounce, transcripcion o LLM: el entrante queda `received` y la persona no recibe nada.
Lo unico que sobrevive es una derivacion ya reservada (handoffs.py).

Derivacion a personas (handoffs.py): transfer_call reserva la rotacion por plantillas antes de responder y la
arranca despues de enviar la respuesta; el toque del boton la toma; con el operador con los datos, durante WA_HANDOFF_RELAY_HOURS los mensajes de la
persona le llegan a el, sin el modelo; y a quien recibe avisos del equipo y escribe se le responde un texto fijo.

Sin texto, telefonos ni tokens en los logs: solo phone_number_id y wamid.
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime
import logging
import time
from collections.abc import Callable, Coroutine
from dataclasses import dataclass, field, replace

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from ..config import settings
from ..conversation import recordings, workflows
from ..conversation.engine import ConversationEngine
from ..conversation.models import ConversationState, Message, TurnMedia
from ..conversation.store import ConversationStore
from ..db import utcnow
from ..llm.prompt import VOICE_NOTE_TAG
from ..models import Client, ConversationRow, WaAccount, WaThread
from ..services import handoff as handoff_service
from ..services import limits, media_store, wa_routing
from . import audio as audio_module
from . import campaigns, handoffs, qr, store, team_notify
from .audio import AudioError, AudioTooLong
from .channel import Channel, capabilities, for_account, recipient
from .crypto import TokenKeyMissing
from .graph import GraphClient, GraphError, MediaTooLarge
from .qr import QrClient

logger = logging.getLogger(__name__)

MESSAGE_TYPES = {"text", "audio", "image", "document", "sticker", "video", "location"}
# Sin respuesta: una reaccion no es un mensaje, y system/unsupported los genera Meta. edit y revoke son cambios de
# un mensaje ya enviado (coexistencia), no mensajes nuevos.
SILENT_TYPES = {"reaction", "system", "unsupported", "ephemeral", "request_welcome", "edit", "revoke"}
# Lo que el dueno escribe desde la app de WhatsApp Business (eco): va al historial como un assistant con este
# nombre, para que el modelo lo vea como lo que dijo una persona (como las personas del equipo).
OWNER_PERSON = "Dueño"
# Campos de webhook de la cuenta (no traen metadata.phone_number_id): se rutean por WABA.
ACCOUNT_EVENT_FIELDS = {"account_update", "phone_number_quality_update", "message_template_status_update"}
# account_update que dejan la cuenta desconectada: el cliente nos quito el acceso o Meta la dio de baja.
DISCONNECT_EVENTS = {"PARTNER_REMOVED", "PARTNER_APP_UNINSTALLED", "ACCOUNT_OFFBOARDED", "ACCOUNT_DELETED"}
# DISABLED_UPDATE depende de ban_info.waba_ban_state: DISABLE desconecta, REINSTATE reconecta
# lo que desconecto un DISABLE y SCHEDULE_FOR_DISABLE solo avisa (la WABA sigue andando).
DISABLED_REASON = "account_update DISABLED_UPDATE"
# Con el reenvio al operador vigente, lo que no se puede reenviar llega como aviso.
RELAY_KINDS = {"image": "imagen", "document": "documento", "sticker": "sticker", "video": "video",
               "location": "ubicación"}
RELAY_AUDIO_FAILED = "[Audio que no se pudo transcribir]"


def _ban_states(value: dict) -> set[str]:
    """waba_ban_state: en los ejemplos de Meta es un texto; se acepta tambien una lista."""
    state = (value.get("ban_info") or {}).get("waba_ban_state") if isinstance(value.get("ban_info"), dict) else None
    states = state if isinstance(state, list) else [state]
    return {str(x).upper() for x in states if x}


def block_reason(s: Session, account: WaAccount) -> str | None:
    """Motivo por cliente o plan para no atender ni conectar una cuenta (WhatsApp, o QR para source=qr), o None.
    El endpoint interno de wa-qr lo usa para cerrar la sesión de una cuenta QR bloqueada."""
    client = s.get(Client, account.client_id)
    if client is None or not client.active:
        # TODO: consumo por mensajes del tier (a definir en el plan); hoy solo se exige cliente activo.
        return "cliente inactivo"
    lim = limits.effective_limits(s, client)
    if not lim.whatsapp:
        return "plan sin WhatsApp"
    if account.source == qr.SOURCE and lim.max_wa_qr_accounts == 0:
        return "plan sin WhatsApp por QR"
    return None


@dataclass
class Item:
    """Un mensaje que espera su turno. voice_note: el texto es la transcripcion de un audio.
    audio: el PCM 16 kHz mono del audio, para grabarlo (record_audio); None si no se graba."""
    ts: int             # timestamp de Meta
    text: str
    wamid: str
    voice_note: bool = False
    audio: bytes | None = None


@dataclass
class Inbox:
    """Mensajes de un contacto que esperan su turno."""
    items: list[Item] = field(default_factory=list)
    contact_name: str | None = None
    timer_task: asyncio.Task | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # loop.time() de la ultima respuesta fija, por texto: cinco fotos dan una respuesta,
    # pero una foto no tapa el aviso de un audio que no se escucho.
    fixed_sent_at: dict[str, float] = field(default_factory=dict)
    pending_audio: int = 0      # audios bajandose o transcribiendose: el turno los espera
    # Esperando el lock para escribirle a la persona (handoffs.py). Un Lock recien soltado da locked() False aunque
    # tenga a alguien esperando: si se borrara el inbox, el siguiente turno tomaria otro lock.
    pending_writers: int = 0

    def chars(self) -> int:
        return sum(len(item.text) for item in self.items)

    def take(self) -> list[Item]:
        items, self.items = self.items, []
        return items

    def idle(self, now: float, window: float) -> bool:
        return (not self.items and not self.lock.locked() and self.pending_audio == 0 and self.pending_writers == 0
                and (self.timer_task is None or self.timer_task.done())
                and all(now - at >= window for at in self.fixed_sent_at.values()))


@dataclass(frozen=True)
class AccountInfo:
    """Lo que se pasa entre tareas: valores, no objetos ORM (cada tarea abre su sesion)."""
    id: str
    client_id: str
    agent_id: str
    phone_number_id: str
    token: str
    own_token: bool = False     # token del cliente (Embedded Signup): si Meta lo rechaza, se desconecta
    # El agente sale de una regla de ruteo por contacto (wa_routes), no del agente por defecto:
    # un hilo abierto con otro agente se corta y sigue con el de la regla (como el operador).
    routed: bool = False
    source: str = "manual"      # qr: WhatsApp por QR (no oficial), via el canal QR


def _ts(value) -> datetime.datetime | None:
    try:
        return datetime.datetime.fromtimestamp(int(value), datetime.UTC).replace(tzinfo=None)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _stamp(msg: dict) -> int:
    try:
        return int(msg.get("timestamp"))
    except (TypeError, ValueError):
        return int(time.time())


def _ordered(items: list[Item]) -> list[Item]:
    """En el orden de Meta: cada mensaje llega en su POST y pueden llegar desordenados.
    El timestamp es en segundos; con el mismo, queda el orden de llegada (sort estable)."""
    return sorted(items, key=lambda item: item.ts)


def _caption_of(msg: dict) -> str | None:
    """El texto que acompaña una imagen, un documento o un video."""
    kind = msg.get("type")
    if kind not in RELAY_KINDS:
        return None
    body = (msg.get(kind) or {}).get("caption")
    return body.strip() if isinstance(body, str) and body.strip() else None


def _text_of(msg: dict) -> str | None:
    """Texto del mensaje: el de un text, o el titulo del boton o la opcion elegida."""
    kind = msg.get("type")
    if kind == "text":
        body = (msg.get("text") or {}).get("body")
    elif kind == "button":
        body = (msg.get("button") or {}).get("text")
    elif kind == "interactive":
        inter = msg.get("interactive") or {}
        body = (inter.get("button_reply") or inter.get("list_reply") or {}).get("title")
    else:
        return None
    return body.strip() if isinstance(body, str) and body.strip() else None


def _error_of(item: dict) -> dict | None:
    errors = item.get("errors")
    if not isinstance(errors, list) or not errors or not isinstance(errors[0], dict):
        return None
    e = errors[0]
    return {"code": e.get("code"), "subcode": (e.get("error_data") or {}).get("subcode"),
            "message": e.get("message") or e.get("title") or ""}


class WhatsAppService:
    def __init__(self, engine: ConversationEngine, sessions: sessionmaker[Session],
                 graph_factory: Callable[[str], GraphClient] | None = None,
                 debounce_seconds: float = settings.wa_debounce_seconds,
                 session_hours: int = settings.wa_session_hours,
                 max_turn_chars: int = settings.wa_max_turn_chars, max_turns: int = settings.wa_max_turns,
                 audio=None, qr_factory: Callable[[str], QrClient] | None = None):
        """audio: lo que transcribe y sintetiza (transcribe, transcribe_recording,
        synthesize_recording); por defecto app/whatsapp/audio.py, un fake en los tests."""
        self.engine = engine
        self.audio = audio or audio_module
        self.sessions = sessions
        self.debounce_seconds = debounce_seconds
        self.session_hours = session_hours
        self.max_turn_chars = max_turn_chars
        self.max_turns = max_turns
        self._graph_factory = graph_factory or (lambda token: GraphClient(token, version=settings.wa_graph_version))
        self._qr_factory = qr_factory or (lambda session_id: qr.make_client(session_id))
        self._graphs: dict[str, GraphClient] = {}
        self._qrs: dict[str, QrClient] = {}
        self._tasks: set[asyncio.Task] = set()      # referencias: que el GC no junte tareas en curso
        self._inbox: dict[tuple[str, str], Inbox] = {}
        self.handoffs = handoffs.TextHandoffs(self)

    # --- Entrada ---

    def handle_payload(self, payload: dict) -> None:
        """Sincronico y rapido: no toca la base ni la red; agenda una tarea por mensaje y
        status, en el orden del payload."""
        if not isinstance(payload, dict):
            return
        for entry in payload.get("entry") or []:
            for change in (entry.get("changes") or []) if isinstance(entry, dict) else []:
                value = change.get("value") if isinstance(change, dict) else None
                if not isinstance(value, dict):
                    continue
                if change.get("field") in ACCOUNT_EVENT_FIELDS:
                    waba_id = str(entry.get("id") or "")
                    self._spawn(self._on_account_event(str(change["field"]), waba_id, value))
                    continue
                pnid = str((value.get("metadata") or {}).get("phone_number_id") or "")
                if change.get("field") == "smb_message_echoes":
                    # Coexistencia: lo que el dueno manda desde la app de WhatsApp Business. Trae "to", no "from".
                    for echo in value.get("message_echoes") or []:
                        if isinstance(echo, dict) and echo.get("id") and echo.get("to"):
                            self._spawn(self._on_echo(pnid, echo))
                    continue
                if not pnid:
                    continue
                names = {c.get("wa_id"): (c.get("profile") or {}).get("name")
                         for c in value.get("contacts") or [] if isinstance(c, dict)}
                for msg in value.get("messages") or []:
                    if isinstance(msg, dict) and msg.get("id") and msg.get("from"):
                        self._spawn(self._on_message(pnid, msg, names.get(msg.get("from"))))
                for st in value.get("statuses") or []:
                    if isinstance(st, dict) and st.get("id") and st.get("status"):
                        self._spawn(self._on_status(pnid, st))

    def end(self, conversation_id: str) -> None:
        """Fin de una conversacion ya cerrada en la base: lo mismo que el corte de una llamada."""
        self._spawn(self._finish(conversation_id))

    async def _finish(self, conversation_id: str) -> None:
        """Despues de la extraccion, el post-call `always` que armo el cierre queda listo para el loop."""
        try:
            await self.engine.finish(conversation_id)
        finally:
            workflows.mark_ended(self.sessions, conversation_id)

    def close_thread(self, s: Session, thread: WaThread) -> None:
        """Cierra el hilo y, en la misma transaccion, arma el post-call `always`. Sin commit; despues, end()."""
        store.close_thread(s, thread)
        if (workflow := self._conversation_workflow(s, thread.conversation_id)) is not None:
            workflows.arm_text_end(s, thread.conversation_id, workflow)

    async def sweep(self) -> int:
        """Cierra las conversaciones vencidas (cada una segun su propia ventana de contexto,
        self._session_minutes) y les hace el fin (extraccion final del clasico)."""
        now = utcnow()
        with self.sessions() as s:
            threads = [t for t in store.open_threads(s) if self._expired(s, t, now)]
            ended = [t.conversation_id for t in threads]
            for t in threads:
                self.close_thread(s, t)
            s.commit()
        for conversation_id in ended:
            self.end(conversation_id)
        return len(ended)

    def _session_minutes(self, s: Session, conversation_id: str) -> float:
        """Minutos sin mensaje del contacto para dar esta conversacion por terminada: los del
        agente que la abrio (Workflow.wa_session_minutes), o si no los fijo, el default global
        (self.session_hours, WA_SESSION_HOURS) convertido a minutos."""
        workflow = self._conversation_workflow(s, conversation_id)
        if workflow is not None and workflow.wa_session_minutes is not None:
            return workflow.wa_session_minutes
        return self.session_hours * 60

    def _conversation_workflow(self, s: Session, conversation_id: str):
        """La version del agente que abrio la conversacion, o None."""
        row = s.get(ConversationRow, conversation_id)
        if row is None or not row.agent_id or not row.agent_version:
            return None
        try:
            return self.engine.definitions.get(row.agent_id, row.agent_version, session=s)
        except KeyError:
            return None

    def _expired(self, s: Session, thread: WaThread, now: datetime.datetime) -> bool:
        minutes = self._session_minutes(s, thread.conversation_id)
        return now - thread.last_user_at >= datetime.timedelta(minutes=minutes)

    def _active_thread(self, s: Session, account_id: str, wa_id: str, now: datetime.datetime) -> WaThread | None:
        """El hilo en curso con este contacto, si no vencio su ventana de contexto temporal."""
        thread = store.open_thread(s, account_id, wa_id)
        if thread is None or self._expired(s, thread, now):
            return None
        return thread

    async def drain(self) -> None:
        """Espera todas las tareas en curso, incluidas las que agenden otras (tests)."""
        while self._tasks:
            await asyncio.wait(list(self._tasks))
            # Los done callbacks (_done, que las saca de _tasks) corren en una vuelta del loop.
            await asyncio.sleep(0)

    async def aclose(self) -> None:
        for graph in self._graphs.values():
            await graph.aclose()
        self._graphs.clear()
        for qr_client in self._qrs.values():
            await qr_client.aclose()
        self._qrs.clear()

    def _spawn(self, coro: Coroutine) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._done)
        return task

    def _done(self, task: asyncio.Task) -> None:
        self._tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            logger.error("wa: tarea fallida: %s", type(task.exception()).__name__,
                         exc_info=task.exception())

    def _graph(self, token: str) -> GraphClient:
        if token not in self._graphs:
            self._graphs[token] = self._graph_factory(token)
        return self._graphs[token]

    def _qr(self, session_id: str) -> QrClient:
        if session_id not in self._qrs:
            self._qrs[session_id] = self._qr_factory(session_id)
        return self._qrs[session_id]

    def _channel(self, info: AccountInfo) -> Channel:
        """El canal de la cuenta: el sidecar QR o la Graph API de Meta, con los clientes en cache.
        La cache de medios subidos de Cloud es por cuenta."""
        return for_account(info.source, info.phone_number_id, info.token, self._graph, self._qr,
                           account_id=info.id, sessions=self.sessions)

    # --- Mensajes ---

    async def _on_message(self, pnid: str, msg: dict, contact_name: str | None) -> None:
        wamid, wa_id = str(msg["id"]), str(msg["from"])
        kind = msg.get("type") or "other"
        text = _text_of(msg)
        kind_db = "text" if text is not None else (kind if kind in MESSAGE_TYPES else "other")
        with self.sessions() as s:
            account = store.account_by_pnid(s, pnid)
            if not store.record_inbound(s, wamid=wamid, account_id=account.id if account else None,
                                        wa_id=wa_id, type=kind_db, meta_ts=_ts(msg.get("timestamp"))):
                logger.info("wa: wamid repetido, se descarta pnid=%s wamid=%s", pnid, wamid)
                return
            reason = self._why_ignore(s, account, wa_id)
            if reason:
                store.set_inbound(s, [wamid], status="ignored")
                s.commit()
                logger.info("wa: entrante ignorado (%s) pnid=%s wamid=%s", reason, pnid, wamid)
                return
            try:
                token = store.token_for(account)
            except TokenKeyMissing:
                store.set_inbound(s, [wamid], status="error")
                s.commit()
                logger.error("wa: no se puede descifrar el token de la cuenta (WA_TOKEN_KEY) pnid=%s", pnid)
                return
            info = AccountInfo(account.id, account.client_id, account.agent_id, pnid, token,
                               store.has_own_token(account), source=account.source)
            attendance = account.attendance
            if (routed := wa_routing.resolve_agent_id(s, account, wa_id)) not in (None, account.agent_id):
                # Ruteo por contacto: a este contacto lo atiende el agente de su regla.
                info = replace(info, agent_id=routed, routed=True)

        if (kind == "button" or (text is not None and not capabilities(info.source).quick_reply)) \
                and await self.handoffs.on_tap(info, wa_id, wamid, msg):
            return
        if attendance == "owner":
            await self._owner_message(info, wa_id, wamid, text)
            return
        key = (pnid, wa_id)
        inbox = self._inbox.setdefault(key, Inbox())
        relaying = self._relaying(info, wa_id)
        if not relaying and kind not in SILENT_TYPES and self._team_reply_due(info, wa_id):
            # Alguien del equipo que le contesta a un aviso: sin LLM y sin abrir una conversacion.
            await self._fixed_reply(info, wa_id, wamid, settings.wa_team_reply, inbox)
            return
        if relaying and text is None and kind in RELAY_KINDS:
            inbox.items.append(Item(_stamp(msg), f"[La persona envió: {RELAY_KINDS[kind]}]", wamid))
            inbox.contact_name = contact_name or inbox.contact_name
            self._arm(info, wa_id, inbox)
            return
        if kind == "audio":
            await self._on_audio(info, wa_id, wamid, msg, contact_name, inbox)
            return
        if text is None:
            body = None if kind in SILENT_TYPES else settings.wa_unsupported_reply
            await self._fixed_reply(info, wa_id, wamid, body, inbox)
            return
        if campaigns.is_optout_text(text) and self._optout(info, wa_id):
            await self._fixed_reply(info, wa_id, wamid, settings.wa_optout_reply, inbox)
            return
        if self._over_cap(info, wamid, inbox):
            return
        inbox.items.append(Item(_stamp(msg), text, wamid))
        inbox.contact_name = contact_name or inbox.contact_name
        self._arm(info, wa_id, inbox)

    async def _owner_message(self, info: AccountInfo, wa_id: str, wamid: str, text: str | None) -> None:
        """Modo owner: el numero lo atiende el dueno y la IA no responde nunca. Solo la baja de campañas (contesta
        una vez) y el reporte de la campaña; el entrante queda received, sin conversacion ni mark_read (sigue sin
        leer en el telefono)."""
        if text is not None and campaigns.is_optout_text(text) and self._campaign_optout(info, wa_id):
            sent = await self._send(self._channel(info), info, wa_id, None, settings.wa_optout_reply)
            with self.sessions() as s:
                store.set_inbound(s, [wamid], status="answered" if sent else "error")
                s.commit()
            return
        if text is not None:
            now = utcnow()
            with self.sessions() as s:
                target = campaigns.reply_target(s, info.id, wa_id, now)
                if target is not None:
                    # Sin conversacion: el reporte de la campaña cuenta la respuesta igual.
                    campaigns.mark_replied(s, target.recipient_id, None, now)
                    s.commit()
        logger.info("wa: entrante en modo owner, sin respuesta pnid=%s wamid=%s", info.phone_number_id, wamid)

    def _campaign_optout(self, info: AccountInfo, wa_id: str) -> bool:
        """Baja pedida en respuesta a una campaña, sin mirar hilo ni reenvio (en owner no hay conversacion propia)."""
        with self.sessions() as s:
            if not campaigns.got_campaign(s, info.id, wa_id):
                return False
            campaigns.add_optout(s, info.client_id, wa_id, "keyword")
            s.commit()
        logger.info("wa: baja de campañas en modo owner pnid=%s", info.phone_number_id)
        return True

    async def _on_echo(self, pnid: str, echo: dict) -> None:
        """Eco de un mensaje que el dueno mando desde la app (coexistencia): fila out con origin='app'. En modo agent
        y con un hilo abierto, su texto se suma a la conversacion como assistant con OWNER_PERSON, bajo el lock del
        contacto (no intercala con el turno ni con la extraccion). En owner, solo la fila."""
        wamid, wa_id = str(echo["id"]), str(echo["to"])
        kind = echo.get("type") or "other"
        text = _text_of(echo) or _caption_of(echo)
        if text is None and kind in RELAY_KINDS:
            text = f"[{RELAY_KINDS[kind]}]"
        kind_db = "text" if text is not None else (kind if kind in MESSAGE_TYPES else "other")
        with self.sessions() as s:
            account = store.account_by_pnid(s, pnid)
            if not store.record_echo(s, wamid=wamid, account_id=account.id if account else None, wa_id=wa_id,
                                     type=kind_db, meta_ts=_ts(echo.get("timestamp"))):
                logger.info("wa: eco repetido, se descarta pnid=%s wamid=%s", pnid, wamid)
                return
            if account is None or text is None or account.attendance != "agent":
                return
            if self._why_ignore(s, account, wa_id) is not None:
                return
            if self._active_thread(s, account.id, wa_id, utcnow()) is None:
                return
            account_id = account.id
        async with self.contact_lock(pnid, wa_id):
            with self.sessions() as s:
                thread = self._active_thread(s, account_id, wa_id, utcnow())
                if thread is None:
                    return
                state = self.engine.store.get(thread.conversation_id)
                if state is None:
                    return
                # Sin await entre releer y guardar: la extraccion del turno tambien lo hace asi.
                state.messages.append(Message(role="assistant", text=text, person=OWNER_PERSON, owner=True))
                self.engine.store.save(state)
                store.set_conversation(s, wamid, thread.conversation_id)
                s.commit()
        logger.info("wa: eco del dueno agregado al hilo pnid=%s wamid=%s", pnid, wamid)

    def _relaying(self, info: AccountInfo, wa_id: str) -> bool:
        with self.sessions() as s:
            return handoffs.active_relay_id(s, info.id, wa_id, utcnow()) is not None

    def _team_reply_due(self, info: AccountInfo, wa_id: str) -> bool:
        """Recibio algo del equipo hace poco y no esta hablando con el agente."""
        with self.sessions() as s:
            return (self._active_thread(s, info.id, wa_id, utcnow()) is None
                    and team_notify.recent_notice(s, info.id, wa_id, settings.wa_team_notice_hours))

    def _over_cap(self, info: AccountInfo, wamid: str, inbox: Inbox) -> bool:
        """Tope por turno: lo que pasa se descarta y el timer no se re-arma (el turno sale)."""
        if inbox.chars() < self.max_turn_chars:
            return False
        with self.sessions() as s:
            store.set_inbound(s, [wamid], status="ignored")
            s.commit()
        logger.info("wa: entrante ignorado (tope de caracteres) pnid=%s wamid=%s", info.phone_number_id, wamid)
        return True

    def _arm(self, info: AccountInfo, wa_id: str, inbox: Inbox) -> None:
        if inbox.timer_task is not None and not inbox.timer_task.done():
            inbox.timer_task.cancel()
        delay = 0 if inbox.chars() >= self.max_turn_chars else self.debounce_seconds
        inbox.timer_task = self._spawn(self._timer(info, wa_id, inbox, delay))

    async def _on_audio(self, info: AccountInfo, wa_id: str, wamid: str, msg: dict,
                        contact_name: str | None, inbox: Inbox) -> None:
        """Baja el audio, lo transcribe y lo suma al turno como nota de voz. Si es muy
        largo, no se entiende o falla el STT o Meta: respuesta fija, sin LLM."""
        if self._over_cap(info, wamid, inbox):
            return
        channel = self._channel(info)
        media = msg.get("audio") if isinstance(msg.get("audio"), dict) else {}
        max_bytes = settings.wa_audio_max_bytes
        text, body, pcm = "", None, b""
        inbox.pending_audio += 1
        started = time.perf_counter()
        try:
            data, mime = await channel.fetch_audio(media, max_bytes)
            if self._records(info.agent_id):
                # Con record_audio, la transcripcion devuelve tambien el PCM para grabarlo.
                text, pcm = await self.audio.transcribe_recording(data, mime)
            else:
                text = await self.audio.transcribe(data, mime)
            logger.info("wa: audio transcripto pnid=%s wamid=%s bytes=%d chars=%d ms=%d", info.phone_number_id,
                        wamid, len(data), len(text), round((time.perf_counter() - started) * 1000))
        except (AudioTooLong, MediaTooLarge) as e:
            body = settings.wa_audio_too_long_reply
            logger.info("wa: audio demasiado largo pnid=%s wamid=%s (%s)", info.phone_number_id, wamid, e)
        except (AudioError, GraphError) as e:
            if isinstance(e, GraphError):
                self._auth_failed(info, channel, e)     # la respuesta fija igual falla y queda registrada
            body = settings.wa_audio_error_reply
            logger.warning("wa: audio sin transcribir pnid=%s wamid=%s error=%s code=%s", info.phone_number_id,
                           wamid, type(e).__name__, getattr(e, "code", None))
        finally:
            inbox.pending_audio -= 1
        if body is None and not text:
            body = settings.wa_audio_empty_reply
        if body is not None and self._relaying(info, wa_id):
            inbox.items.append(Item(_stamp(msg), RELAY_AUDIO_FAILED, wamid))
            inbox.contact_name = contact_name or inbox.contact_name
            self._arm(info, wa_id, inbox)
            return
        if body is not None:
            await self._fixed_reply(info, wa_id, wamid, body, inbox)
            if inbox.items:
                self._arm(info, wa_id, inbox)    # un texto que esperaba a este audio
            return
        inbox.items.append(Item(_stamp(msg), text, wamid, voice_note=True, audio=pcm or None))
        inbox.contact_name = contact_name or inbox.contact_name
        self._arm(info, wa_id, inbox)

    def _records(self, agent_id: str) -> bool:
        """Si el agente graba los audios (record_audio): la transcripcion devuelve el PCM."""
        try:
            return self.engine.definitions.current(agent_id)[1].record_audio
        except KeyError:
            return False

    def _optout(self, info: AccountInfo, wa_id: str) -> bool:
        """Baja pedida en respuesta a una campaña: solo si este numero le mando alguna y no hay
        una conversacion en curso ni reenvio al operador (ahi un "no gracias" es parte de la charla)."""
        with self.sessions() as s:
            if handoffs.active_relay_id(s, info.id, wa_id, utcnow()) is not None \
                    or self._active_thread(s, info.id, wa_id, utcnow()) is not None \
                    or not campaigns.got_campaign(s, info.id, wa_id):
                return False
            campaigns.add_optout(s, info.client_id, wa_id, "keyword")
            s.commit()
        logger.info("wa: baja de campañas pnid=%s", info.phone_number_id)
        return True

    def _why_ignore(self, s: Session, account: WaAccount | None, wa_id: str) -> str | None:
        if account is None:
            return "phone_number_id sin cuenta"
        if not account.active:
            return "cuenta inactiva"
        if account.status == "disconnected":
            return "cuenta desconectada"
        return block_reason(s, account)

    async def _fixed_reply(self, info: AccountInfo, wa_id: str, wamid: str, body: str | None,
                           inbox: Inbox) -> None:
        """Imagen, audio que no se pudo transcribir, etc.: respuesta fija en texto, sin LLM,
        una por texto y ventana de debounce (body None: ninguna, ej. una reaccion). No entra en
        conversations.messages (escribir fuera del motor romperia el undo del turno)."""
        channel = self._channel(info)
        now = asyncio.get_running_loop().time()
        # Se decide antes de cualquier await: cinco fotos juntas dan una sola respuesta.
        last = inbox.fixed_sent_at.get(body) if body is not None else None
        reply = body is not None and (last is None or now - last >= self.debounce_seconds)
        if reply:
            inbox.fixed_sent_at[body] = now
        await self._mark_read(channel, info, wamid)
        if not reply:
            with self.sessions() as s:
                store.set_inbound(s, [wamid], status="ignored")
                s.commit()
            self._prune(now)
            return
        with self.sessions() as s:
            thread = self._active_thread(s, info.id, wa_id, utcnow())
            conversation_id = thread.conversation_id if thread else None
        sent = await self._send(channel, info, wa_id, conversation_id, body)
        with self.sessions() as s:
            store.set_inbound(s, [wamid], status="answered" if sent else "error", conversation_id=conversation_id)
            s.commit()
        self._prune(now)

    def _prune(self, now: float) -> None:
        if len(self._inbox) > 256:
            for key in [k for k, ib in self._inbox.items() if ib.idle(now, self.debounce_seconds)]:
                del self._inbox[key]

    async def _timer(self, info: AccountInfo, wa_id: str, inbox: Inbox, delay: float) -> None:
        await asyncio.sleep(delay)
        if inbox.pending_audio:
            return      # el audio que termine re-arma el timer: el turno sale con el audio
        # El turno va en otra tarea: re-armar el timer cancela solo la espera, nunca un turno en curso.
        self._spawn(self._flush(info, wa_id, inbox))

    async def _flush(self, info: AccountInfo, wa_id: str, inbox: Inbox) -> None:
        async with inbox.lock:
            if inbox.items:
                await self._turn(info, wa_id, inbox, _ordered(inbox.take()))
        key = (info.phone_number_id, wa_id)
        if self._inbox.get(key) is inbox and inbox.idle(asyncio.get_running_loop().time(), self.debounce_seconds):
            del self._inbox[key]

    def _text(self, items: list[Item]) -> str:
        """Si el turno mezcla texto escrito y audios, cada transcripcion lleva VOICE_NOTE_TAG
        en su linea: lo escrito no se trata como posible error de reconocimiento."""
        mixed = len({item.voice_note for item in items}) > 1
        return "\n".join(f"{VOICE_NOTE_TAG} {item.text}" if mixed and item.voice_note else item.text
                         for item in items)[:self.max_turn_chars]

    @staticmethod
    def _media(items: list[Item]) -> TurnMedia:
        """Modalidad del turno. user_voice_note: todo el mensaje es transcripcion (si se
        mezcla con texto, la marca va por linea en _text). La respuesta sale como nota de
        voz en mirror si hubo algun audio."""
        heard = any(item.voice_note for item in items)
        mode = settings.wa_audio_reply
        return TurnMedia(user_voice_note=bool(items) and all(item.voice_note for item in items),
                         reply_voice_note=mode == "always" or (mode == "mirror" and heard))

    def _record_incoming(self, state: ConversationState, items: list[Item]) -> None:
        """Graba el audio entrante del turno (record_audio) y lo asocia al mensaje del usuario,
        como en una llamada. Un solo WAV: los audios del turno van en un mismo mensaje del motor
        (su texto se une en uno)."""
        if not any(item.audio for item in items):
            return
        try:
            if not self.engine.workflow(state).record_audio:
                return
        except KeyError:
            return
        seq = recordings.append_recording(state.conversation_id, b"".join(i.audio for i in items if i.audio))
        if seq is not None:
            self.engine.mark_recording(state.conversation_id, seq, role="user")

    @staticmethod
    def _other_agent(s: Session, conversation_id: str, agent_id: str) -> bool:
        row = s.get(ConversationRow, conversation_id)
        return row is not None and row.agent_id != agent_id

    @staticmethod
    def _cuts_open_thread(s: Session, conversation_id: str, info: AccountInfo) -> bool:
        """Con el hilo en curso de otro agente: una regla por contacto lo corta, salvo que el hilo lo
        haya abierto una campaña (esa conversacion termina con el agente de la campaña)."""
        return info.routed and not campaigns.is_campaign_conversation(s, conversation_id)

    def _full(self, s: Session, conversation_id: str) -> bool:
        row = s.get(ConversationRow, conversation_id)
        return row is not None and len(row.messages or []) >= 2 * self.max_turns

    async def _relay_turn(self, info: AccountInfo, wa_id: str, items: list[Item]) -> bool:
        """Con el reenvio vigente, el turno va al operador, sin el modelo. Corre bajo el lock del contacto y ya
        paso por el debounce y la transcripcion. False si no hay reenvio: turno normal."""
        wamids = [item.wamid for item in items]
        now = utcnow()
        with self.sessions() as s:
            account = s.get(WaAccount, info.id)
            conversation_id = (handoffs.active_relay_id(s, info.id, wa_id, now)
                               if account is not None and account.active and account.attendance != "owner" else None)
            if conversation_id is None:
                return False
            store.touch_thread(s, conversation_id, now)
            store.set_inbound(s, wamids, status="received", conversation_id=conversation_id)
            s.commit()
        await self._mark_read(self._channel(info), info, wamids[-1])
        lines = [f"[audio] {item.text}" if item.voice_note else item.text for item in items]
        await self.handoffs.relay(conversation_id, self._text(items), "\n".join(lines),
                                  self._media(items).user_voice_note)
        with self.sessions() as s:
            store.set_inbound(s, wamids, status="answered")
            s.commit()
        return True

    async def _turn(self, info: AccountInfo, wa_id: str, inbox: Inbox, items: list[Item]) -> None:
        if await self._relay_turn(info, wa_id, items):
            return
        wamids = [item.wamid for item in items]
        now = utcnow()
        with self.sessions() as s:
            account = s.get(WaAccount, info.id)
            if account is None or not account.active or account.attendance == "owner":
                # Desactivada o pasada a owner mientras esperaba el debounce: sin LLM ni mark_read.
                store.set_inbound(s, wamids, status="ignored")
                s.commit()
                return
            thread = self._active_thread(s, info.id, wa_id, now)
            if thread is not None and self._full(s, thread.conversation_id):
                thread = None       # tope de turnos: sigue en otra, como si hubiera vencido
            elif (thread is not None and self._other_agent(s, thread.conversation_id, info.agent_id)
                  and self._cuts_open_thread(s, thread.conversation_id, info)):
                thread = None       # otro agente manda: el hilo sigue en otra conversacion
            ended = None
            created = thread is None
            if thread is None and (last := store.last_thread(s, info.id, wa_id)) and last.closed_at is None:
                # Vencida o en el tope y sin cerrar todavia: termina ahora, como un corte.
                self.close_thread(s, last)
                ended = last.conversation_id
            if thread is not None:
                conversation_id = thread.conversation_id
                store.touch_thread(s, conversation_id, now)
            else:
                # El cliente escribe primero: sin apertura, su mensaje es el turno 1. Si responde a
                # una campaña, la apertura es la plantilla que recibio, con el agente de la campaña.
                target = campaigns.reply_target(s, info.id, wa_id, now)
                try:
                    state = self._new_conversation(s, info, target, wa_id, account)
                except KeyError:
                    store.set_inbound(s, wamids, status="ignored")
                    s.commit()
                    logger.warning("wa: el agente de la cuenta no existe o esta archivado pnid=%s",
                                   info.phone_number_id)
                    if ended:
                        self.end(ended)
                    return
                conversation_id = state.conversation_id
                # Como en voz, una respuesta a una campaña no deriva.
                if target is None:
                    self._fill_areas(s, state)
                # Conversacion e hilo en la misma transaccion.
                ConversationStore.add(s, state)
                store.add_thread(s, conversation_id=conversation_id, account=account, wa_id=wa_id,
                                 contact_name=inbox.contact_name, client_id=info.client_id)
                if target is not None:
                    campaigns.mark_replied(s, target.recipient_id, conversation_id, now)
            store.set_inbound(s, wamids, status="received", conversation_id=conversation_id)
            s.commit()
        if ended:
            self.end(ended)

        channel = self._channel(info)
        await self._mark_read(channel, info, wamids[-1])
        if created:
            try:
                # El webhook ya respondio; lo que espera es este contacto, hasta el timeout_ms del pre-call.
                await self.engine.run_pre_call(conversation_id, actor=f"wa:{wa_id}")
            except Exception:
                logger.exception("wa: fallo el pre-call pnid=%s wamid=%s", info.phone_number_id, wamids[-1])
        retracted = None
        media_ids: list[str] = []
        try:
            media = self._media(items)
            state, turn = await self.engine.process_turn(conversation_id, self._text(items), media=media,
                                                         actor=f"wa:{wa_id}")
            media_ids = list(state.messages[-1].media or []) if state.messages else []
            if inbox.items:
                # Llegaron mas mientras respondia el LLM: la respuesta no salio, se rehace
                # el turno con todo (una sola vez; lo que llegue despues va en el siguiente).
                retracted = turn
                self.engine.retract_last_turn(conversation_id)
                items = _ordered(items + inbox.take())
                wamids = [item.wamid for item in items]
                with self.sessions() as s:
                    store.set_inbound(s, wamids, status="received", conversation_id=conversation_id)
                    s.commit()
                await self._mark_read(channel, info, wamids[-1])
                media = self._media(items)
                state, turn = await self.engine.process_turn(conversation_id, self._text(items), media=media,
                                                             actor=f"wa:{wa_id}")
                media_ids = list(state.messages[-1].media or []) if state.messages else []
        except Exception:
            logger.exception("wa: fallo el turno pnid=%s wamid=%s", info.phone_number_id, wamids[-1])
            if retracted is None or not retracted.handoff:
                with self.sessions() as s:
                    store.set_inbound(s, wamids, status="error")
                    s.commit()
                return
            # El modelo ya habia decidido derivar y fallo su segundo intento: vale esa derivacion.
            turn = retracted
            media_ids = list(retracted.media or [])
            self.handoffs._append(conversation_id, "user", self._text(items), media.user_voice_note)
            if retracted.assistant_message:
                self.handoffs._append(conversation_id, "assistant", retracted.assistant_message)
            state = self.engine.store.get(conversation_id)
            # Los medios se envian con la derivacion ahora: no quedan para el turno siguiente.
            if state is not None:
                state.progress.carry_media = []
                self.engine.store.save(state)

        # Sin await hasta reservar: lo que se le promete a la persona ya esta escrito, y si esto se corta el barrido lo
        # retoma. Solo el ultimo turno deriva, y no se despachan dos rotaciones.
        area = self.handoffs.transfer_area(state, turn)
        booking = self.handoffs.reserve(conversation_id, area, media.reply_voice_note) if area is not None else None
        self._record_incoming(state, items)
        reply = turn.assistant_message.strip()[:settings.wa_max_reply_chars]
        if booking is not None and not reply:
            reply = self.handoffs.transfer_text(conversation_id, booking.text_area_id)
        sent = True
        if reply and media.reply_voice_note and len(reply) <= settings.wa_audio_max_reply_chars:
            sent = await self._send_audio(channel, info, wa_id, state, reply)
            if sent:
                self.engine.mark_voice_note(conversation_id)
            else:
                # Fallback: la misma respuesta en texto (puede quedar con numeros en palabras).
                sent = await self._send(channel, info, wa_id, conversation_id, reply)
        elif reply:
            sent = await self._send(channel, info, wa_id, conversation_id, reply)
        with self.sessions() as s:
            store.set_inbound(s, wamids, status="answered" if sent else "error")
            s.commit()
        if booking is not None and booking.lease is not None:
            self.handoffs.start(conversation_id, booking.lease)
        if media_ids:
            await self._send_medias(channel, info, wa_id, conversation_id, media_ids)

    def _fill_areas(self, s: Session, state: ConversationState) -> None:
        """Las areas a las que puede derivar esta conversacion: las del agente con plantilla."""
        workflow = self.engine.definitions.get(state.agent_id, state.agent_version, session=s)
        state.progress.handoff_areas = handoff_service.call_areas(s, state.client_id, workflow.handoff,
                                                                  channel="whatsapp")

    def _new_conversation(self, s: Session, info: AccountInfo, target: campaigns.ReplyTarget | None,
                          wa_id: str, account: WaAccount) -> ConversationState:
        """KeyError si el agente no existe o esta archivado. El de la campaña archivado: el del numero. La
        respuesta a una campaña lleva los datos del contacto de la campaña (fuente contact) y queda como saliente."""
        phone = "+" + wa_id.lstrip("+")
        call = {"from": phone, "to": account.display_phone_number, "phone": phone,
                "direction": "outbound" if target is not None else "inbound", "mode": "whatsapp"}
        values = {"contact": target.vars} if target is not None else None
        if target is not None and target.agent_id:
            try:
                return self.engine.new_conversation(target.agent_id, info.client_id, session=s, channel="whatsapp",
                                                    opening=target.opening, variables=values, call=call)[0]
            except KeyError:
                logger.warning("wa: el agente de la campaña %s esta archivado: responde el del numero",
                               target.campaign_id)
        opening = target.opening if target is not None else False
        return self.engine.new_conversation(info.agent_id, info.client_id, session=s, channel="whatsapp",
                                            opening=opening, variables=values, call=call)[0]

    def _auth_failed(self, info: AccountInfo, channel: Channel, e: GraphError) -> bool:
        """El canal rechazo el token (190 o 401 de Meta): solo desconecta si es del cliente; si es el
        global, solo se loguea. True si es un error de autenticacion."""
        if channel.account_reason(e) != "token_rejected":
            return False
        if not info.own_token:
            logger.error("wa: el token global (WA_ACCESS_TOKEN) fue rechazado pnid=%s code=%s",
                         info.phone_number_id, e.code)
            return True
        with self.sessions() as s:
            account = s.get(WaAccount, info.id)
            if account is not None and account.status != "disconnected":
                store.mark_status(s, account, "disconnected", f"token_invalid code={e.code}")
                s.commit()
                logger.warning("wa: cuenta desconectada (token rechazado) pnid=%s code=%s",
                               info.phone_number_id, e.code)
        return True

    async def _mark_read(self, channel: Channel, info: AccountInfo, wamid: str) -> None:
        try:
            await channel.mark_read(wamid)
        except GraphError as e:
            logger.warning("wa: mark_read fallo pnid=%s wamid=%s code=%s", info.phone_number_id, wamid, e.code)

    async def _send(self, channel: Channel, info: AccountInfo, wa_id: str,
                    conversation_id: str | None, body: str) -> bool:
        """Manda un texto y lo registra. Si Meta lo rechaza (ej. 131047, fuera de la
        ventana de 24 h) se guarda el error y no se reintenta."""
        return await self._deliver(channel, info, wa_id, conversation_id, "text", channel.send_text(wa_id, body))

    async def send_team(self, info: AccountInfo, wa_id: str, conversation_id: str | None, body: str, kind: str,
                        detail: dict | None = None) -> bool:
        """Texto libre al equipo, con su tipo en wa_messages (team_notice o team_relay). `detail`: propósito, área y
        persona; el texto (`body`) se guarda siempre."""
        channel = self._channel(info)
        return await self._deliver(channel, info, wa_id, conversation_id, kind, channel.send_text(wa_id, body),
                                   detail=None if detail is None else {**detail, "body": body})

    def account_info(self, s: Session, account_id: str | None, client_id: str | None) -> AccountInfo | None:
        """Lo necesario para enviar por una cuenta del cliente, o None si hoy no se puede."""
        account = s.get(WaAccount, account_id) if account_id else None
        if account is None or account.client_id != client_id or self._why_ignore(s, account, ""):
            return None
        try:
            token = store.token_for(account)
        except TokenKeyMissing:
            logger.error("wa: no se puede descifrar el token de la cuenta (WA_TOKEN_KEY) pnid=%s",
                         account.phone_number_id)
            return None
        return AccountInfo(account.id, account.client_id, account.agent_id, account.phone_number_id, token,
                           store.has_own_token(account), source=account.source)

    @contextlib.asynccontextmanager
    async def contact_lock(self, phone_number_id: str, wa_id: str):
        """El lock de los turnos de un contacto, para escribir en su conversacion fuera de un turno. No se puede usar
        desde un turno, que ya lo tiene."""
        key = (phone_number_id, wa_id)
        inbox = self._inbox.setdefault(key, Inbox())
        inbox.pending_writers += 1
        try:
            async with inbox.lock:
                yield
        finally:
            inbox.pending_writers -= 1
            if self._inbox.get(key) is inbox and inbox.idle(asyncio.get_running_loop().time(), self.debounce_seconds):
                del self._inbox[key]

    async def _send_medias(self, channel: Channel, info: AccountInfo, wa_id: str,
                           conversation_id: str, media_ids: list[str]) -> None:
        """Manda los medios de la respuesta despues del texto o la nota de voz, uno por mensaje y en orden.
        Una falla no corta los demas ni cambia `answered`; la fila de `conversation_media` queda `enviado` o
        `fallido` y cada envio deja su fila en `wa_messages` (`detail.media_id`)."""
        for media_id in media_ids:
            with self.sessions() as s:
                row = media_store.get(s, info.client_id, media_id)
                if row is None or not media_store.live(row):
                    logger.warning("wa: medio inexistente, vencido o rechazado, se omite pnid=%s media=%s",
                                   info.phone_number_id, media_id)
                    continue
                mime = row.mime or ""
                kind = "image" if mime.startswith("image/") else "video" if mime == "video/mp4" else None
                caption = row.caption or ""
                sha256 = row.sha256 or ""
                try:
                    path = media_store.path_of(row) if kind and sha256 else None
                except ValueError:
                    path = None
                if path is None:
                    media_store.set_status(s, info.client_id, media_id, media_store.STATUS_FAILED,
                                           "archivo invalido")
                    s.commit()
                    logger.warning("wa: medio invalido, no se envia pnid=%s media=%s",
                                   info.phone_number_id, media_id)
                    continue
            try:
                data = await asyncio.to_thread(path.read_bytes)
            except OSError:
                with self.sessions() as s:
                    media_store.set_status(s, info.client_id, media_id, media_store.STATUS_FAILED,
                                           "archivo no disponible")
                    s.commit()
                logger.warning("wa: medio sin archivo, no se envia pnid=%s media=%s",
                               info.phone_number_id, media_id)
                continue
            sent = await self._deliver(channel, info, wa_id, conversation_id, kind,
                                       channel.send_media(wa_id, kind, data, mime, caption, sha256),
                                       detail={"media_id": media_id})
            with self.sessions() as s:
                media_store.set_status(s, info.client_id, media_id,
                                       media_store.STATUS_SENT if sent else media_store.STATUS_FAILED,
                                       None if sent else "envio fallido")
                s.commit()

    async def _deliver(self, channel: Channel, info: AccountInfo, wa_id: str, conversation_id: str | None,
                       kind: str, request: Coroutine, detail: dict | None = None) -> bool:
        """Un envío por el canal, registrado en wa_messages (sent o failed, con el error)."""
        try:
            out_wamid = await request
        except GraphError as e:
            logger.warning("wa: envio fallido pnid=%s code=%s subcode=%s", info.phone_number_id, e.code, e.subcode)
            self._auth_failed(info, channel, e)
            with self.sessions() as s:
                store.record_outbound(s, wamid=None, account_id=info.id, conversation_id=conversation_id,
                                      wa_id=wa_id, type=kind, status="failed", detail=detail,
                                      error={"code": e.code, "subcode": e.subcode, "message": e.message})
                s.commit()
            return False
        with self.sessions() as s:
            # Un status failed puede llegar antes que esta respuesta: la fila ya esta y no retrocede.
            failed = store.record_outbound(s, wamid=out_wamid, account_id=info.id, conversation_id=conversation_id,
                                           wa_id=wa_id, type=kind, status="sent",
                                           detail=detail).status == "failed"
            s.commit()
        return not failed

    async def _send_audio(self, channel: Channel, info: AccountInfo, wa_id: str,
                          state: ConversationState, body: str) -> bool:
        """Sintetiza la respuesta, la manda como nota de voz por el canal. False si algo falla
        (el que llama la manda en texto). Un fallo del TTS no llego a Meta: solo se loguea;
        uno de la subida o el envio queda como fila audio failed. Con record_audio, el PCM
        de la nota enviada se graba y se asocia a la respuesta (_record_incoming, del otro lado)."""
        pnid, conversation_id = info.phone_number_id, state.conversation_id
        started = time.perf_counter()
        try:
            voice = audio_module.pick_voice(self.engine.workflow(state).agent.voice)
            pcm, ogg = await self.audio.synthesize_recording(body, voice)
        except (AudioError, KeyError) as e:
            logger.warning("wa: nota de voz sin sintetizar, va en texto pnid=%s conversation=%s error=%s",
                           pnid, conversation_id, type(e).__name__)
            return False
        tts_ms = round((time.perf_counter() - started) * 1000)
        try:
            out_wamid = await channel.send_voice_note(wa_id, ogg)
        except GraphError as e:
            logger.warning("wa: nota de voz no enviada, va en texto pnid=%s code=%s subcode=%s",
                           pnid, e.code, e.subcode)
            self._auth_failed(info, channel, e)
            with self.sessions() as s:
                store.record_outbound(s, wamid=None, account_id=info.id, conversation_id=conversation_id,
                                      wa_id=wa_id, type="audio", status="failed",
                                      error={"code": e.code, "subcode": e.subcode, "message": e.message})
                s.commit()
            return False
        with self.sessions() as s:
            store.record_outbound(s, wamid=out_wamid, account_id=info.id, conversation_id=conversation_id,
                                  wa_id=wa_id, type="audio", status="sent")
            s.commit()
        if self.engine.workflow(state).record_audio:
            seq = recordings.append_recording(conversation_id, pcm)
            if seq is not None:
                self.engine.mark_recording(conversation_id, seq, role="assistant")
        logger.info("wa: nota de voz enviada pnid=%s bytes=%d tts_ms=%d total_ms=%d", pnid, len(ogg), tts_ms,
                    round((time.perf_counter() - started) * 1000))
        return True

    # --- Eventos de la cuenta ---

    async def _on_account_event(self, field: str, waba_id: str, value: dict) -> None:
        event = str(value.get("event") or "")
        if field == "account_update":
            waba_id = str((value.get("waba_info") or {}).get("waba_id") or waba_id)
            with self.sessions() as s:
                accounts = store.accounts_by_waba(s, waba_id) if waba_id else []
                if event in DISCONNECT_EVENTS:
                    reason = f"account_update {event}"
                    info = value.get("disconnection_info")
                    if isinstance(info, dict) and info.get("reason"):
                        reason = f"{reason} {info['reason']}"
                    for account in accounts:
                        store.mark_status(s, account, "disconnected", reason)
                elif event == "DISABLED_UPDATE":
                    states = _ban_states(value)
                    for account in accounts:
                        if "DISABLE" in states:
                            store.mark_status(s, account, "disconnected", DISABLED_REASON)
                        elif "REINSTATE" in states and account.status == "disconnected" \
                                and account.status_reason == DISABLED_REASON:
                            store.mark_status(s, account, "connected")
                    logger.warning("wa: DISABLED_UPDATE waba=%s waba_ban_state=%s", waba_id, sorted(states))
                s.commit()
            logger.info("wa: account_update event=%s waba=%s cuentas=%d", event, waba_id, len(accounts))
        elif field == "phone_number_quality_update":
            number = store.digits(value.get("display_phone_number"))
            limit = value.get("current_limit")
            matched = 0
            with self.sessions() as s:
                for account in store.accounts_by_waba(s, waba_id) if waba_id and number else []:
                    if store.digits(account.display_phone_number) == number:
                        matched += 1
                        if limit:
                            account.messaging_limit = str(limit)[:32]
                s.commit()
            logger.info("wa: phone_number_quality_update event=%s waba=%s limit=%s cuentas=%d", event, waba_id,
                        limit, matched)
        else:   # message_template_status_update: la UI lista las plantillas en vivo
            logger.info("wa: message_template_status_update event=%s waba=%s template=%s name=%s reason=%s",
                        event, waba_id, value.get("message_template_id"), value.get("message_template_name"),
                        value.get("reason"))

    # --- Statuses ---

    async def _on_status(self, pnid: str, st: dict) -> None:
        kwargs = {"wamid": str(st["id"]), "status": str(st["status"]), "error": _error_of(st),
                  "meta_ts": _ts(st.get("timestamp")), "wa_id": str(st.get("recipient_id") or "")}
        for attempt in (1, 2):
            with self.sessions() as s:
                account = store.account_by_pnid(s, pnid)
                account_id = account.id if account else None
                store.apply_status(s, account_id=account_id, **kwargs)
                try:
                    s.commit()
                except IntegrityError:      # otro registro del mismo wamid en el medio: se reintenta como update
                    s.rollback()
                    continue
            if kwargs["status"] == "failed" and account_id:
                await self.handoffs.on_failed(account_id, kwargs["wamid"])
            return
        logger.warning("wa: status sin registrar pnid=%s wamid=%s", pnid, kwargs["wamid"])


_service: WhatsAppService | None = None


async def get_service() -> WhatsAppService:
    """Async a proposito: corre en el loop y no en el threadpool, asi dos webhooks
    simultaneos al arrancar no crean dos servicios (cada uno con su inbox y su lock)."""
    global _service
    if _service is None:
        from ..db import get_sessionmaker
        from ..runtime import get_conversation_engine

        _service = WhatsAppService(get_conversation_engine(), get_sessionmaker())
    return _service


SWEEP_SECONDS = 300


async def sweep_loop(interval: float = SWEEP_SECONDS) -> None:
    """Corre en la app (lifespan): termina las conversaciones de WhatsApp vencidas."""
    while True:
        await asyncio.sleep(interval)
        try:
            if n := await (await get_service()).sweep():
                logger.info("wa: %d conversaciones vencidas terminadas", n)
        except Exception:
            logger.exception("wa: fallo el barrido de conversaciones vencidas")


async def handoff_loop(interval: float | None = None) -> None:
    """Corre en la app (lifespan): tramos de la rotacion vencidos y entregas por retomar (handoffs.py)."""
    while True:
        await asyncio.sleep(interval or settings.wa_handoff_tick_seconds)
        try:
            await (await get_service()).handoffs.sweep()
        except Exception:
            logger.exception("wa: fallo el barrido de la rotacion")
