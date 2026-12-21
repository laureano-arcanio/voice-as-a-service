"""Mensajes: los chats de WhatsApp y los salientes que no son parte de un chat (avisos al equipo, plantillas de
campañas, ecos del dueño), en una lista por fecha (docs/features/WHATSAPP.md, "Mensajes")."""
import datetime
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, literal, not_, or_, select
from sqlalchemy.orm import Session

from ..models import (
    Agent,
    Campaign,
    CampaignContact,
    Client,
    ConversationRow,
    WaAccount,
    WaMessage,
    WaThread,
)
from . import field_filters, phones
from .field_filters import FieldCondition
from .reports import Reports, _utc, iso

TEAM_TYPES = ("team_notice", "team_relay")
KNOWN_TYPES = (*TEAM_TYPES, "template")
FAILED = ("failed", "not_sent")


@dataclass
class MessageFilter:
    client_id: str | None = None
    account_id: str | None = None
    agent_id: str | None = None         # solo chats: los salientes no tienen agente ni analisis
    fields: list[FieldCondition] = field(default_factory=list)   # datos del analisis, en AND
    direction: str | None = None        # in | out
    type: str | None = None             # chat | team_notice | team_relay | template | app | other
    status: str | None = None           # active | closed | sent | delivered | read | failed
    date_from: datetime.date | None = None
    date_to: datetime.date | None = None
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("UTC"))

    def _dates(self, col) -> list:
        conds = []
        if self.date_from:
            conds.append(col >= _utc(self.date_from, self.tz))
        if self.date_to:
            conds.append(col < _utc(self.date_to + datetime.timedelta(days=1), self.tz))
        return conds

    def wants_chats(self) -> bool:
        return (self.direction in (None, "in") and self.type in (None, "chat")
                and self.status in (None, "active", "closed"))

    def wants_messages(self) -> bool:
        return (self.direction in (None, "out") and self.type != "chat" and self.status not in ("active", "closed")
                and not self.agent_id and not self.fields)

    def chat_query(self):
        q = (select(literal("chat").label("kind"), ConversationRow.id.label("id"),
                    ConversationRow.created_at.label("created_at"))
             .select_from(WaThread).join(ConversationRow, ConversationRow.id == WaThread.conversation_id)
             .where(ConversationRow.channel == "whatsapp", *self._dates(ConversationRow.created_at)))
        if self.client_id:
            q = q.where(ConversationRow.client_id == self.client_id)
        if self.account_id:
            q = q.where(WaThread.account_id == self.account_id)
        if self.agent_id:
            q = q.where(ConversationRow.agent_id == self.agent_id)
        q = q.where(*field_filters.conditions(self.fields))
        if self.status == "closed":
            q = q.where(or_(WaThread.closed_at.is_not(None), ConversationRow.status == "completed"))
        elif self.status == "active":
            q = q.where(WaThread.closed_at.is_(None), ConversationRow.status != "completed")
        return q

    def message_query(self):
        client = func.coalesce(WaMessage.client_id, WaAccount.client_id)
        # Un saliente propio (no la respuesta del agente dentro de un chat) o el eco del dueño sin chat.
        own = and_(WaMessage.origin.is_(None),
                   or_(WaMessage.type.in_(TEAM_TYPES), WaMessage.conversation_id.is_(None)))
        echo = and_(WaMessage.origin == "app", WaMessage.conversation_id.is_(None),
                    WaAccount.show_owner_messages.is_(True))
        q = (select(literal("message").label("kind"), WaMessage.id.label("id"), WaMessage.created_at.label("created_at"))
             .select_from(WaMessage).outerjoin(WaAccount, WaAccount.id == WaMessage.account_id)
             .where(WaMessage.direction == "out", or_(own, echo), *self._dates(WaMessage.created_at)))
        if self.client_id:
            q = q.where(client == self.client_id)
        if self.account_id:
            q = q.where(WaMessage.account_id == self.account_id)
        if self.type == "app":
            q = q.where(WaMessage.origin == "app")
        elif self.type in KNOWN_TYPES:
            q = q.where(WaMessage.origin.is_(None), WaMessage.type == self.type)
        elif self.type == "other":
            q = q.where(WaMessage.origin.is_(None), not_(WaMessage.type.in_(KNOWN_TYPES)))
        if self.status == "failed":
            q = q.where(WaMessage.status.in_(FAILED))
        elif self.status:
            q = q.where(WaMessage.status == self.status)
        return q


def _clean(d: dict | None) -> dict:
    return d if isinstance(d, dict) else {}


class Messages:
    def __init__(self, s: Session, reports: Reports):
        self.s = s
        self.reports = reports

    def page(self, flt: MessageFilter, limit: int, offset: int) -> tuple[list[dict], int]:
        parts = []
        if flt.wants_chats():
            parts.append(flt.chat_query())
        if flt.wants_messages():
            parts.append(flt.message_query())
        if not parts:
            return [], 0
        union = parts[0].union_all(*parts[1:]).subquery() if len(parts) > 1 else parts[0].subquery()
        total = self.s.scalar(select(func.count()).select_from(union)) or 0
        rows = self.s.execute(select(union.c.kind, union.c.id).order_by(union.c.created_at.desc(), union.c.id)
                              .limit(limit).offset(offset)).all()
        chats = self._chats([i for k, i in rows if k == "chat"])
        msgs = self._messages([i for k, i in rows if k == "message"])
        items = [(chats if k == "chat" else msgs)[i] for k, i in rows]
        self._agenda_names(items)
        return items, total

    def _agenda_names(self, items: list[dict]) -> None:
        """El nombre del contacto de la agenda por el teléfono, si el ítem no trae uno."""
        keys = {}
        for i in items:
            if not i["name"] and i["client_id"] and i["wa_id"]:
                try:
                    keys[i["_key"]] = (i["client_id"], phones.normalize_phone(i["wa_id"]))
                except ValueError:
                    pass
        found = self.reports._contacts(set(keys.values()))
        for i in items:
            contact = found.get(keys.get(i["_key"]))
            if contact and not i["name"]:
                i["name"] = contact.name
            i.pop("_key")

    def _chats(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        q = (select(ConversationRow, WaThread, WaAccount.display_phone_number, Agent.name, Client.name)
             .join(WaThread, WaThread.conversation_id == ConversationRow.id)
             .outerjoin(WaAccount, WaAccount.id == WaThread.account_id)
             .outerjoin(Agent, Agent.id == ConversationRow.agent_id)
             .outerjoin(Client, Client.id == ConversationRow.client_id)
             .where(ConversationRow.id.in_(ids)))
        out = {}
        for conv, thread, number, agent_name, client_name in self.s.execute(q):
            workflow = self.reports.workflow(conv)
            closed = thread.closed_at is not None or conv.status == "completed"
            out[conv.id] = {
                "id": conv.id, "kind": "chat", "direction": "in", "type": "chat", "purpose": None,
                "created_at": iso(conv.created_at), "client_id": conv.client_id, "client_name": client_name,
                "wa_id": thread.wa_id, "name": thread.contact_name or (conv.fields or {}).get("contact_name"),
                "business_number": number, "status": "closed" if closed else "active", "error": None,
                "conversation_id": conv.id, "agent_name": agent_name, "area_name": None, "template_name": None,
                "has_analysis": workflow is not None and workflow.analysis is not None and workflow.external is None,
                "analysis_status": conv.analysis_status, "agent_version": conv.agent_version, "_key": conv.id}
        return out

    def _message_rows(self, ids: list[str]):
        client = func.coalesce(WaMessage.client_id, WaAccount.client_id)
        return self.s.execute(
            select(WaMessage, WaAccount.display_phone_number, client, Client.name)
            .outerjoin(WaAccount, WaAccount.id == WaMessage.account_id)
            .outerjoin(Client, Client.id == client).where(WaMessage.id.in_(ids)))

    @staticmethod
    def _item(msg: WaMessage, number: str | None, client_id: str | None, client_name: str | None) -> dict:
        detail = _clean(msg.detail)
        echo = msg.origin == "app"
        return {
            "id": msg.id, "kind": "message", "direction": msg.direction, "type": "app" if echo else msg.type,
            "purpose": detail.get("purpose"), "created_at": iso(msg.created_at), "client_id": client_id,
            "client_name": client_name, "wa_id": msg.wa_id, "name": detail.get("person_name"),
            "business_number": number, "status": msg.status, "error": msg.error,
            "conversation_id": msg.conversation_id, "agent_name": None, "area_name": detail.get("area_name"),
            "template_name": _clean(detail.get("template")).get("name"),
            "has_analysis": False, "analysis_status": None, "agent_version": None, "_key": msg.id}

    def _messages(self, ids: list[str]) -> dict[str, dict]:
        if not ids:
            return {}
        return {m.id: self._item(m, number, cid, cname) for m, number, cid, cname in self._message_rows(ids)}

    def detail(self, message_id: str, client_id: str | None) -> dict | None:
        """El saliente que es fila de Mensajes y del cliente (None: cualquiera, el admin), o None."""
        visible = MessageFilter(client_id=client_id).message_query().subquery()
        if self.s.scalar(select(visible.c.id).where(visible.c.id == message_id)) is None:
            return None
        row = self._message_rows([message_id]).first()
        msg, number, cid, cname = row
        item = self._item(msg, number, cid, cname)
        self._agenda_names([item])
        detail = _clean(msg.detail)
        origin, origin_kind = None, None
        if msg.conversation_id:
            conv = self.s.get(ConversationRow, msg.conversation_id)
            if conv is not None and conv.client_id == cid and cid is not None:
                origin = conv.id
                origin_kind = "chat" if conv.channel == "whatsapp" else "call"
        campaign = None
        if detail.get("campaign_id") and cid:
            c = self.s.get(Campaign, detail["campaign_id"])
            if c is not None and c.client_id == cid:
                campaign = {"id": c.id, "name": c.name}
        reply = None
        if msg.wamid:
            reply = self.s.scalar(select(CampaignContact.conversation_id).where(
                or_(CampaignContact.wamid == msg.wamid, CampaignContact.followup_wamid == msg.wamid),
                CampaignContact.conversation_id.is_not(None)).limit(1))
            if reply and (rc := self.s.get(ConversationRow, reply)) and rc.client_id != cid:
                reply = None
        item.update({"conversation_id": origin, "origin_kind": origin_kind, "detail": detail,
                     "updated_at": iso(msg.updated_at), "campaign": campaign, "reply_conversation_id": reply})
        return item
