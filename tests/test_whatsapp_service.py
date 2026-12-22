"""WhatsApp fase 1: del payload del webhook (forma real de Meta, tests/fixtures/wa) al
motor y la respuesta. El service se prueba directo con drain(): el TestClient no
espera las tareas de fondo."""
import asyncio
import copy
import datetime
import hashlib
import json
import logging
import uuid
from pathlib import Path

import httpx
import pytest
from sqlalchemy import select

from app.agents.definitions import DbDefinitions
from app.agents.templates import reference_data
from app.config import settings
from app.conversation.engine import ConversationEngine
from app.conversation.models import AgentTurn
from app.conversation.store import ConversationStore
from app.db import utcnow
from app.models import (
    Agent,
    Client,
    ConversationMedia,
    ConversationRow,
    Tier,
    WaAccount,
    WaMediaUpload,
    WaMessage,
    WaThread,
)
from app.services import agents as agent_service
from app.services import media_store
from app.services.errors import Conflict, NotFound
from app.whatsapp import store
from app.whatsapp.graph import GraphClient, GraphError
from app.whatsapp.service import WhatsAppService

from .helpers import FakeLLM

FIXTURES = Path(__file__).parent / "fixtures" / "wa"
PNID = "100000000000002"
WA_ID = "5493510000000"
SEND_TO = "543510000000"  # el wa_id argentino sin el 9 (recipient)


def fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text())


def text_payload(body: str, wamid: str, pnid: str = PNID) -> dict:
    p = fixture("text.json")
    value = p["entry"][0]["changes"][0]["value"]
    value["metadata"]["phone_number_id"] = pnid
    value["messages"][0].update(id=wamid, text={"body": body})
    return p


def status_payload(name: str, wamid: str) -> dict:
    p = fixture(name)
    p["entry"][0]["changes"][0]["value"]["statuses"][0]["id"] = wamid
    return p


class FakeGraph:
    """send_text devuelve wamid.out1, wamid.out2...; fail: GraphError a levantar en send_text.
    Media: get_media da file_size (media_size) y la url; download_media, los bytes de media_data;
    fail_media / fail_upload / fail_audio: GraphError a levantar en cada paso.
    imagenes y videos: upload_media devuelve media.up1, media.up2...; send_image/send_video responden
    wamid.media1...; fail_image_for permite fallar el envio de un media_id una vez."""

    def __init__(self):
        self.sent: list[tuple[str, str, str]] = []
        self.read: list[str] = []
        self.fail: GraphError | None = None
        self.log: list[str] = []
        self.media_size = 1234
        self.media_mime = "audio/ogg; codecs=opus"
        self.media_data = b"OggS-entrante"
        self.media_asked: list[tuple[str, str]] = []
        self.downloaded: list[str] = []
        self.uploaded: list[tuple[str, bytes]] = []
        self.uploaded_meta: list[tuple[str, str, str]] = []
        self.audios: list[tuple[str, str, str, bool]] = []
        self.images: list[tuple[str, str, str, str | None]] = []
        self.videos: list[tuple[str, str, str, str | None]] = []
        self.image_calls: list[tuple[str, str, str, str | None]] = []
        self.fail_image_for: dict[str, GraphError] = {}
        self.media_seq = 0
        self.fail_media: GraphError | None = None
        self.fail_upload: GraphError | None = None
        self.fail_audio: GraphError | None = None

    async def get_media(self, media_id, phone_number_id=None):
        if self.fail_media:
            raise self.fail_media
        self.media_asked.append((media_id, phone_number_id))
        return {"url": f"https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid={media_id}",
                "mime_type": self.media_mime, "sha256": "AAAA", "file_size": self.media_size, "id": media_id,
                "messaging_product": "whatsapp"}

    async def download_media(self, url, max_bytes):
        self.downloaded.append(url)
        return self.media_data

    async def upload_media(self, pnid, data, mime_type="audio/ogg", filename="respuesta.ogg"):
        if self.fail_upload:
            raise self.fail_upload
        self.uploaded.append((pnid, data))
        self.uploaded_meta.append((pnid, mime_type, filename))
        return f"media.up{len(self.uploaded)}"

    async def send_audio(self, pnid, to, media_id, voice=True):
        if self.fail_audio:
            raise self.fail_audio
        self.audios.append((pnid, to, media_id, voice))
        self.log.append("audio")
        return {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to}],
                "messages": [{"id": f"wamid.audio{len(self.audios)}"}]}

    async def send_image(self, pnid, to, media_id, caption=None):
        self.image_calls.append((pnid, to, media_id, caption))
        failure = self.fail_image_for.pop(media_id, None)
        if failure is not None:
            raise failure
        self.images.append((pnid, to, media_id, caption))
        self.log.append("image")
        self.media_seq += 1
        return {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to}],
                "messages": [{"id": f"wamid.media{self.media_seq}"}]}

    async def send_video(self, pnid, to, media_id, caption=None):
        self.videos.append((pnid, to, media_id, caption))
        self.log.append("video")
        self.media_seq += 1
        return {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to}],
                "messages": [{"id": f"wamid.media{self.media_seq}"}]}

    async def send_text(self, pnid, to, body):
        if self.fail:
            raise self.fail
        self.sent.append((pnid, to, body))
        self.log.append("text")
        return {"messaging_product": "whatsapp", "contacts": [{"input": to, "wa_id": to}],
                "messages": [{"id": f"wamid.out{len(self.sent)}"}]}

    async def mark_read(self, pnid, wamid):
        self.read.append(wamid)
        return {"success": True}

    async def aclose(self):
        pass


class Wa:
    pass


def make_wa(sessions, template="demo_booking", llm=None, graph=None, audio=None,
            record_audio=False, wa_session_minutes=None) -> Wa:
    w = Wa()
    with sessions() as s:
        tier = Tier(name="T", unified_minutes=False)
        s.add(tier)
        s.flush()
        client = Client(name="Acme", slug="acme", tier_id=tier.id)
        s.add(client)
        s.flush()
        definition = reference_data(template)
        if record_audio:
            definition["record_audio"] = True
        if wa_session_minutes is not None:
            definition["wa_session_minutes"] = wa_session_minutes
        agent = agent_service.create_agent(s, client, name="Turnos", slug="turnos", description="",
                                           definition=definition, template_id=None, user_id=None)
        s.flush()
        account = store.create_account(s, client_id=client.id, agent_id=agent.id, phone_number_id=PNID,
                                       waba_id="100000000000001", display_phone_number="+1 555 000 0000")
        s.commit()
        w.client_id, w.agent_id, w.account_id = client.id, agent.id, account.id
    w.sessions = sessions
    w.llm = llm or FakeLLM()
    w.engine = ConversationEngine(w.llm, ConversationStore(sessions), DbDefinitions(sessions))
    w.graph = graph or FakeGraph()
    w.audio = audio
    w.service = WhatsAppService(w.engine, sessions, graph_factory=lambda token: w.graph,
                                debounce_seconds=0.05, session_hours=24, audio=audio)
    return w


def reply(text="¡Hola! ¿En qué te ayudo?", **kw) -> AgentTurn:
    return AgentTurn(assistant_message=text, **kw)


def messages(sessions, **where) -> list[WaMessage]:
    with sessions() as s:
        q = select(WaMessage).order_by(WaMessage.created_at)
        for k, v in where.items():
            q = q.where(getattr(WaMessage, k) == v)
        return list(s.scalars(q))


def conversations(sessions) -> list[ConversationRow]:
    with sessions() as s:
        return list(s.scalars(select(ConversationRow).order_by(ConversationRow.created_at)))


async def send(w: Wa, *payloads) -> None:
    for p in payloads:
        w.service.handle_payload(p)
    await w.service.drain()


async def test_text_gets_a_reply(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply("Hola, soy Sofía. ¿Para qué día querés el turno?")))
    await send(w, text_payload("hola, quiero un turno", "wamid.in1"))

    assert w.graph.sent == [(PNID, SEND_TO, "Hola, soy Sofía. ¿Para qué día querés el turno?")]
    assert w.graph.read == ["wamid.in1"]
    (conv,) = conversations(sessions)
    assert conv.channel == "whatsapp" and conv.client_id == w.client_id
    # Sin apertura: el primer mensaje es el del cliente.
    assert [m["role"] for m in conv.messages] == ["user", "assistant"]
    assert conv.messages[0]["text"] == "hola, quiero un turno"
    assert w.engine.store.get(conv.id).channel == "whatsapp"
    # {{call.*}}: el que escribe es la otra punta; el numero de la cuenta, el nuestro.
    assert w.engine.store.get(conv.id).progress.call == {"id": conv.id, "from": "+" + WA_ID, "to": "+15550000000",
                                                          "phone": "+" + WA_ID, "direction": "inbound",
                                                          "mode": "whatsapp"}
    (inb,) = messages(sessions, direction="in")
    assert (inb.wamid, inb.status, inb.type, inb.conversation_id) == ("wamid.in1", "answered", "text", conv.id)
    (out,) = messages(sessions, direction="out")
    assert (out.wamid, out.status, out.conversation_id, out.account_id) == ("wamid.out1", "sent", conv.id, w.account_id)
    with sessions() as s:
        thread = s.get(WaThread, conv.id)
        assert (thread.wa_id, thread.contact_name, thread.account_id) == (WA_ID, "Contacto Prueba", w.account_id)


async def test_repeated_wamid_is_one_turn(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply(), reply()))
    p = text_payload("hola", "wamid.dup")
    await send(w, p, copy.deepcopy(p))
    await send(w, copy.deepcopy(p))    # reenvio de Meta mas tarde
    assert len(w.llm.calls) == 1 and len(w.graph.sent) == 1
    assert len(messages(sessions, direction="in")) == 1


async def test_messages_in_the_window_are_one_turn(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    for i, body in enumerate(["hola", "quería saber", "el precio"]):
        w.service.handle_payload(text_payload(body, f"wamid.m{i}"))
        await asyncio.sleep(0.01)
    await w.service.drain()
    assert [c[0] for c in w.llm.calls] == ["hola\nquería saber\nel precio"]
    assert len(w.graph.sent) == 1 and w.graph.read == ["wamid.m2"]
    assert {m.status for m in messages(sessions, direction="in")} == {"answered"}


async def test_text_arriving_while_the_llm_answers_redoes_the_turn(sessions):
    started, gate = asyncio.Event(), asyncio.Event()

    class SlowLLM(FakeLLM):
        async def converse(self, workflow, state, user_message, on_message=None):
            started.set()
            await gate.wait()
            return await super().converse(workflow, state, user_message, on_message)

    w = make_wa(sessions, llm=SlowLLM(reply("vieja"), reply("combinada")))
    w.service.handle_payload(text_payload("hola", "wamid.a"))
    await asyncio.wait_for(started.wait(), 1)
    w.service.handle_payload(text_payload("quiero un turno", "wamid.b"))
    gate.set()
    await w.service.drain()
    assert [c[0] for c in w.llm.calls] == ["hola", "hola\nquiero un turno"]
    assert [b for _, _, b in w.graph.sent] == ["combinada"]
    (conv,) = conversations(sessions)
    assert [m["text"] for m in conv.messages] == ["hola\nquiero un turno", "combinada"]


async def test_text_arriving_while_the_llm_answers_keeps_the_media_ids(sessions):
    """El turno deshecho ya habia guardado medios: el combinado los conserva en su respuesta (carry_media)."""
    from app.conversation.models import ToolSettings
    from app.tools.conversation import TurnTools
    from app.tools.runtime import ToolContext

    started, gate = asyncio.Event(), asyncio.Event()

    class SlowMediaLLM(FakeLLM):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.media = iter(["m1", "m2"])

        async def converse(self, workflow, state, user_message, on_message=None, tools=None):
            started.set()
            await gate.wait()
            if tools is not None:
                tools.media.append(next(self.media))
            return await super().converse(workflow, state, user_message, on_message, tools=tools)

    w = make_wa(sessions, llm=SlowMediaLLM(reply("vieja"), reply("combinada")))
    w.engine.tools.turn = lambda workflow, state, actor: TurnTools(
        specs=[], ctx=ToolContext(), settings=ToolSettings())
    w.service.handle_payload(text_payload("hola", "wamid.a"))
    await asyncio.wait_for(started.wait(), 1)
    w.service.handle_payload(text_payload("quiero un turno", "wamid.b"))
    gate.set()
    await w.service.drain()
    assert [c[0] for c in w.llm.calls] == ["hola", "hola\nquiero un turno"]
    (conv,) = conversations(sessions)
    assert [m["text"] for m in conv.messages] == ["hola\nquiero un turno", "combinada"]
    assert conv.messages[-1]["media"] == ["m1", "m2"]


def image_payload(wamid: str) -> dict:
    p = fixture("audio.json")
    msg = p["entry"][0]["changes"][0]["value"]["messages"][0]
    del msg["audio"]
    msg.update(id=wamid, type="image", image={"mime_type": "image/jpeg", "sha256": "CCCC", "id": "300000000000001"})
    return p


async def test_image_gets_fixed_reply_without_llm(sessions):
    """Los audios se transcriben (tests/test_whatsapp_audio.py); imagenes y archivos no."""
    from app.config import settings

    w = make_wa(sessions)
    await send(w, image_payload("wamid.img1"), image_payload("wamid.img2"))   # dos juntas: una respuesta
    assert w.llm.calls == []
    assert [b for _, _, b in w.graph.sent] == [settings.wa_unsupported_reply]
    assert "imágenes" in settings.wa_unsupported_reply
    assert conversations(sessions) == []
    assert sorted(m.status for m in messages(sessions, direction="in")) == ["answered", "ignored"]
    assert {m.type for m in messages(sessions, direction="in")} == {"image"}
    assert len(messages(sessions, direction="out")) == 1
    assert w.graph.media_asked == []


async def test_status_before_send_and_failed(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    # El read llega antes de que send_text devuelva el wamid (o es de otro envio).
    await send(w, status_payload("status_read.json", "wamid.out1"))
    (row,) = messages(sessions, direction="out")
    assert (row.status, row.conversation_id) == ("read", None)

    await send(w, text_payload("hola", "wamid.in1"))
    (row,) = messages(sessions, direction="out")
    assert row.status == "read" and row.conversation_id is not None   # no retrocede a sent

    await send(w, status_payload("status_failed.json", "wamid.out1"))
    (row,) = messages(sessions, direction="out")
    assert row.status == "failed" and row.error["code"] == 131047 and row.error["message"]


async def test_completed_conversation_continues_in_the_session(sessions):
    # Por WhatsApp el chat sigue despues del cierre: el siguiente mensaje retoma la misma
    # conversacion con el historial (2-oct-2026: un "si" despues de un cierre abria otra y el
    # agente saludaba de cero).
    w = make_wa(sessions, llm=FakeLLM(reply("Listo, ¿te mando el link?", status="completed"), reply("Ahí va.")))
    await send(w, text_payload("no quiero reunion", "wamid.1"))
    await send(w, text_payload("si", "wamid.2"))
    (conv,) = conversations(sessions)
    assert [m["text"] for m in conv.messages] == ["no quiero reunion", "Listo, ¿te mando el link?", "si", "Ahí va."]


async def test_completed_conversation_then_new_one_after_the_session(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply("Listo, te esperamos. ¡Chau!", status="completed"), reply("¡Hola de nuevo!")))
    await send(w, text_payload("confirmo", "wamid.1"))
    with sessions() as s:
        thread = s.scalar(select(WaThread))
        thread.last_user_at -= datetime.timedelta(hours=25)
        s.commit()
    await send(w, text_payload("otra cosa", "wamid.2"))
    first, second = conversations(sessions)
    assert first.status == "completed" and second.status == "active"
    assert second.agent_id == first.agent_id == w.agent_id
    assert second.messages[0]["text"] == "otra cosa"


async def test_closed_conversation_starts_a_new_one_with_the_current_version(sessions):
    # La conversacion corre con la version con que empezo: cerrarla desde el dashboard hace que el
    # proximo mensaje empiece otra, con la vigente (2-oct-2026: el agente paso a classic y el chat
    # seguia con el motor viejo).
    w = make_wa(sessions, llm=FakeLLM(reply(), reply()))
    await send(w, text_payload("hola", "wamid.1"))
    with sessions() as s:
        agent = s.get(Agent, w.agent_id)
        agent_service.update_definition(s, agent, {**agent.definition, "prompt": "Otra base."}, None)
        store.close_thread(s, s.scalar(select(WaThread)))
        s.commit()
    await send(w, text_payload("hola de nuevo", "wamid.2"))
    first, second = conversations(sessions)
    assert (first.agent_version, second.agent_version) == (1, 2)
    assert second.messages[0]["text"] == "hola de nuevo"


async def test_session_expires_after_hours(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply(), reply(), reply()))
    await send(w, text_payload("hola", "wamid.1"))
    await send(w, text_payload("sigo", "wamid.2"))
    assert len(conversations(sessions)) == 1
    with sessions() as s:
        thread = s.scalar(select(WaThread))
        thread.last_user_at -= datetime.timedelta(hours=25)
        s.commit()
    await send(w, text_payload("volví", "wamid.3"))
    old, new = conversations(sessions)
    assert old.status == "active" and len(old.messages) == 4   # queda incompleta, como un corte
    assert new.messages[0]["text"] == "volví"


async def test_wa_session_minutes_del_agente_acorta_la_ventana(sessions):
    # El agente fija una ventana de contexto mas corta que el default global (24 hs, con que
    # arranca el service): a los 30 min sin mensajes del contacto, ya abre otra conversacion.
    w = make_wa(sessions, llm=FakeLLM(reply(), reply()), wa_session_minutes=15)
    await send(w, text_payload("hola", "wamid.1"))
    with sessions() as s:
        thread = s.scalar(select(WaThread))
        thread.last_user_at -= datetime.timedelta(minutes=30)
        s.commit()
    await send(w, text_payload("volví", "wamid.2"))
    old, new = conversations(sessions)
    assert old.status == "active" and new.messages[0]["text"] == "volví"


async def test_wa_session_minutes_del_agente_extiende_la_ventana(sessions):
    # Con una ventana mas larga que el default global, el mismo vencimiento que en
    # test_session_expires_after_hours (25 hs) no corta la conversacion.
    w = make_wa(sessions, llm=FakeLLM(reply(), reply()), wa_session_minutes=48 * 60)
    await send(w, text_payload("hola", "wamid.1"))
    with sessions() as s:
        thread = s.scalar(select(WaThread))
        thread.last_user_at -= datetime.timedelta(hours=25)
        s.commit()
    await send(w, text_payload("sigo", "wamid.2"))
    (conv,) = conversations(sessions)
    assert [m["text"] for m in conv.messages] == ["hola", reply().assistant_message, "sigo",
                                                   reply().assistant_message]


@pytest.mark.parametrize("what", ["client", "account", "unknown_pnid"])
async def test_ignored(sessions, caplog, what):
    caplog.set_level(logging.INFO, logger="app.whatsapp")
    w = make_wa(sessions, llm=FakeLLM(reply()))
    with sessions() as s:
        if what == "client":
            s.get(Client, w.client_id).active = False
        elif what == "account":
            s.get(WaAccount, w.account_id).active = False
        s.commit()
    pnid = "999" if what == "unknown_pnid" else PNID
    await send(w, text_payload("hola", "wamid.x", pnid=pnid))
    assert w.llm.calls == [] and w.graph.sent == [] and conversations(sessions) == []
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "ignored"
    assert "ignorado" in caplog.text
    assert WA_ID not in caplog.text and "hola" not in caplog.text


async def test_send_error_is_saved_without_retry(sessions):
    graph = FakeGraph()
    graph.fail = GraphError("Re-engagement message", code=131047, status=400)
    w = make_wa(sessions, llm=FakeLLM(reply()), graph=graph)
    await send(w, text_payload("hola", "wamid.1"))
    (out,) = messages(sessions, direction="out")
    assert (out.wamid, out.status, out.error["code"]) == (None, "failed", 131047)
    assert out.conversation_id is not None
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "error"
    assert len(w.llm.calls) == 1


async def test_llm_failure_marks_error_and_sends_nothing(sessions):
    w = make_wa(sessions, llm=FakeLLM())   # sin turnos: el LLM falla
    await send(w, text_payload("hola", "wamid.1"))
    assert w.graph.sent == []
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "error"


async def test_classic_on_whatsapp_works_like_a_call(sessions):
    # El canal no cambia el trabajo del motor: el clasico extrae al despedirse o al terminar la
    # conversacion, no en cada turno (2-oct-2026: por WhatsApp extraia en cada turno).
    w = make_wa(sessions, llm=FakeLLM(reply(), reply("Listo, ¡chau!", status="completed"), extractions=[{}]))
    await send(w, text_payload("hola, soy Ana", "wamid.1"))
    assert w.llm.extract_calls == []
    await send(w, text_payload("para el lunes", "wamid.2"))
    await w.engine.wait_extraction(conversations(sessions)[0].id)
    assert len(w.llm.extract_calls) == 1


async def test_expired_conversation_ends_like_a_hangup(sessions):
    # Vencida (24 h sin mensajes del contacto): el barrido la cierra y hace la extraccion final,
    # como el corte de una llamada; el proximo mensaje abre otra.
    w = make_wa(sessions, llm=FakeLLM(reply(), reply()))
    await send(w, text_payload("hola, soy Ana", "wamid.1"))
    assert await w.service.sweep() == 0
    with sessions() as s:
        s.scalar(select(WaThread)).last_user_at -= datetime.timedelta(hours=25)
        s.commit()
    assert await w.service.sweep() == 1
    await w.service.drain()
    assert len(w.llm.extract_calls) == 1
    assert await w.service.sweep() == 0          # ya cerrada: no se vuelve a terminar
    await send(w, text_payload("otra cosa", "wamid.2"))
    assert len(conversations(sessions)) == 2 and len(w.llm.extract_calls) == 1


async def test_expired_without_sweep_ends_when_the_contact_writes_again(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply(), reply()))
    await send(w, text_payload("hola", "wamid.1"))
    with sessions() as s:
        s.scalar(select(WaThread)).last_user_at -= datetime.timedelta(hours=25)
        s.commit()
    await send(w, text_payload("otra cosa", "wamid.2"))
    first, second = conversations(sessions)
    with sessions() as s:
        closed = {t.conversation_id: t.closed_at for t in s.scalars(select(WaThread))}
    assert closed[first.id] is not None and closed[second.id] is None
    assert len(w.llm.extract_calls) == 1         # la extraccion final de la primera


async def test_sweep_respeta_la_ventana_del_agente(sessions):
    # El barrido es global (todas las cuentas), pero cada hilo vence segun la ventana de SU
    # agente, no un session_minutes unico.
    w = make_wa(sessions, llm=FakeLLM(reply()), wa_session_minutes=15)
    await send(w, text_payload("hola", "wamid.1"))
    with sessions() as s:
        s.scalar(select(WaThread)).last_user_at -= datetime.timedelta(minutes=30)
        s.commit()
    assert await w.service.sweep() == 1
    await w.service.drain()
    assert len(w.llm.extract_calls) == 1


async def test_with_real_graph_client(sessions):
    """La request que sale a Meta, con GraphClient sobre httpx.MockTransport."""
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append((request.url.path, json.loads(request.content), request.headers["authorization"]))
        body = json.loads(request.content)
        if body.get("status") == "read":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(200, json={"messaging_product": "whatsapp", "messages": [{"id": "wamid.real"}]})

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    w = make_wa(sessions, llm=FakeLLM(reply("¡Hola!")))
    w.service = WhatsAppService(w.engine, sessions, debounce_seconds=0.01,
                                graph_factory=lambda token: GraphClient(token, http=http))
    await send(w, text_payload("hola", "wamid.1"))
    await http.aclose()
    paths = [p for p, _, _ in requests]
    assert paths == [f"/v25.0/{PNID}/messages"] * 2
    assert requests[0][1] == {"messaging_product": "whatsapp", "status": "read", "message_id": "wamid.1"}
    assert requests[1][1]["to"] == SEND_TO and requests[1][1]["text"] == {"body": "¡Hola!"}
    (out,) = messages(sessions, direction="out")
    assert out.wamid == "wamid.real"


def test_store_accounts(sessions, monkeypatch):
    from cryptography.fernet import Fernet

    from app.config import settings

    w = make_wa(sessions)
    monkeypatch.setattr(settings, "wa_access_token", "global")
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    with sessions() as s:
        with pytest.raises(Conflict):
            store.create_account(s, client_id=w.client_id, agent_id=w.agent_id, phone_number_id=PNID,
                                 waba_id="1", display_phone_number="x")
        s.rollback()
        with pytest.raises(NotFound):
            store.create_account(s, client_id=w.client_id, agent_id="otro", phone_number_id="123",
                                 waba_id="1", display_phone_number="x")
        account = store.get_account(s, w.account_id)
        assert store.token_for(account) == "global"
        store.update_account(s, account, access_token="propio")
        assert store.token_for(account) == "propio"
        assert account.access_token.startswith("fernet:") and "propio" not in account.access_token
        store.update_account(s, account, access_token="", active=False)
        assert account.access_token is None and not account.active
        assert [a.id for a in store.list_accounts(s, w.client_id)] == [w.account_id]
        assert store.list_accounts(s, "otro") == []


def test_cli_wa_account_is_idempotent(sessions, capsys):
    from app.cli import wa_account

    w = make_wa(sessions)
    with sessions() as s:
        wa_account(s, "200", "300", "+1 555 145 6632", "acme", "turnos", None)
        wa_account(s, "200", "300", "+1 555 145 6633", "acme", "turnos", "Prueba")
    with sessions() as s:
        a = store.account_by_pnid(s, "200")
        assert (a.display_phone_number, a.name, a.client_id, a.access_token) == ("+1 555 145 6633", "Prueba",
                                                                                 w.client_id, None)
        assert len(store.list_accounts(s)) == 2


# --- Hallazgos de la revision de la fase 1 ---

def stamped(body: str, wamid: str, ts: int) -> dict:
    p = text_payload(body, wamid)
    p["entry"][0]["changes"][0]["value"]["messages"][0]["timestamp"] = str(ts)
    return p


async def test_turn_follows_meta_timestamps_not_arrival(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    # Dos POST que llegan desordenados: el turno va en el orden en que se escribieron.
    w.service.handle_payload(stamped("quería saber el precio", "wamid.b", 1790000001))
    w.service.handle_payload(stamped("hola", "wamid.a", 1790000000))
    await w.service.drain()
    assert [c[0] for c in w.llm.calls] == ["hola\nquería saber el precio"]


async def test_turn_chars_cap(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    w.service = WhatsAppService(w.engine, sessions, graph_factory=lambda token: w.graph,
                                debounce_seconds=5, session_hours=24, max_turn_chars=10)
    for i, body in enumerate(["12345678", "abcdef", "no entra"]):
        w.service.handle_payload(text_payload(body, f"wamid.c{i}"))
    await asyncio.wait_for(w.service.drain(), 1)     # al llegar al tope no espera el debounce
    assert [c[0] for c in w.llm.calls] == ["12345678\na"]
    status = {m.wamid: m.status for m in messages(sessions, direction="in")}
    assert status == {"wamid.c0": "answered", "wamid.c1": "answered", "wamid.c2": "ignored"}


async def test_turns_cap_opens_another_conversation(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply(), reply(), reply()))
    w.service = WhatsAppService(w.engine, sessions, graph_factory=lambda token: w.graph,
                                debounce_seconds=0.01, session_hours=24, max_turns=2)
    for i, body in enumerate(["uno", "dos", "tres"]):
        await send(w, text_payload(body, f"wamid.t{i}"))
    first, second = conversations(sessions)
    assert [m["text"] for m in first.messages if m["role"] == "user"] == ["uno", "dos"]
    assert second.messages[0]["text"] == "tres"


async def test_get_service_is_one_instance(sessions, monkeypatch):
    from app import db, runtime
    from app.whatsapp import service as service_module

    monkeypatch.setattr(service_module, "_service", None)
    monkeypatch.setattr(runtime, "get_conversation_engine",
                        lambda: ConversationEngine(FakeLLM(), ConversationStore(sessions)))
    monkeypatch.setattr(db, "get_sessionmaker", lambda: sessions)
    # Async: corre en el loop, no en el threadpool de FastAPI.
    assert asyncio.iscoroutinefunction(service_module.get_service)
    a, b = await asyncio.gather(service_module.get_service(), service_module.get_service())
    assert a is b


def test_conversation_engine_is_one_per_process(sessions, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from app import runtime

    monkeypatch.setattr(runtime, "_engine", None)
    monkeypatch.setattr(runtime, "get_sessionmaker", lambda: sessions)
    with ThreadPoolExecutor(8) as pool:
        engines = list(pool.map(lambda _: runtime.get_conversation_engine(), range(16)))
    assert all(e is engines[0] for e in engines)


def test_sql_errors_hide_parameters():
    from app.db import make_engine

    assert make_engine("sqlite://").hide_parameters is True


def test_recipient_quita_el_9_de_celulares_argentinos():
    from app.whatsapp.service import recipient

    assert recipient("5493513962553") == "543513962553"
    assert recipient("543513962553") == "543513962553"
    assert recipient("15551456632") == "15551456632"
    assert recipient("549351") == "549351"


# ---------- coexistencia: modo owner y ecos ----------

def set_attendance(w: Wa, mode: str) -> None:
    with w.sessions() as s:
        s.get(WaAccount, w.account_id).attendance = mode
        s.commit()


def echo_payload(echo: dict, pnid: str = PNID) -> dict:
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "100000000000001", "time": 1, "changes": [{
                "field": "smb_message_echoes",
                "value": {"messaging_product": "whatsapp", "metadata": {"phone_number_id": pnid},
                          "message_echoes": [echo]}}]}]}


def an_echo(wamid: str, to: str = WA_ID, **extra) -> dict:
    return {"id": wamid, "to": to, "timestamp": "1760000000", "type": "text",
            "text": {"body": "Te llamo en un rato"}, **extra}


async def test_owner_never_calls_the_llm_or_marks_read(sessions):
    """Modo owner: el numero lo atiende el dueno. Texto, audio, imagen y boton quedan received, sin conversacion."""
    w = make_wa(sessions, llm=FakeLLM(reply()))
    set_attendance(w, "owner")
    image = copy.deepcopy(fixture("text.json"))
    value = image["entry"][0]["changes"][0]["value"]
    value["messages"] = [{"id": "wamid.img", "from": WA_ID, "timestamp": "1760000000", "type": "image",
                          "image": {"id": "media1", "mime_type": "image/jpeg"}}]
    button = copy.deepcopy(image)
    button["entry"][0]["changes"][0]["value"]["messages"] = [
        {"id": "wamid.btn", "from": WA_ID, "timestamp": "1760000000", "type": "button",
         "button": {"text": "Sí", "payload": "si"}}]
    audio = copy.deepcopy(image)
    audio["entry"][0]["changes"][0]["value"]["messages"] = [
        {"id": "wamid.aud", "from": WA_ID, "timestamp": "1760000000", "type": "audio",
         "audio": {"id": "media2", "mime_type": "audio/ogg"}}]
    await send(w, text_payload("hola", "wamid.t"), image, button, audio)
    assert w.llm.calls == [] and w.graph.sent == [] and w.graph.read == [] and w.graph.downloaded == []
    assert conversations(sessions) == []
    assert [m.status for m in messages(sessions, direction="in")] == ["received"] * 4


async def test_change_to_owner_during_debounce_ignores_the_turn(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    w.service.handle_payload(text_payload("hola", "wamid.in1"))
    await asyncio.sleep(0.01)     # el mensaje ya esta en debounce
    set_attendance(w, "owner")
    await w.service.drain()
    assert w.llm.calls == [] and w.graph.sent == [] and w.graph.read == []
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "ignored" and conversations(sessions) == []


async def test_owner_optout_replies_without_mark_read(sessions):
    from app.models import ContactOptout
    w = make_wa(sessions, llm=FakeLLM())
    set_attendance(w, "owner")
    with w.sessions() as s:
        from app.whatsapp import campaigns
        campaigns.add_optout(s, w.client_id, "5493515550009", "manual")   # no: otra persona
        s.commit()
        assert s.get(ContactOptout, (w.client_id, "+5493515550009", "whatsapp")) is not None
    await send(w, text_payload("No me interesa", "wamid.in1"))
    # Sin campaña previa no hay baja ni respuesta: la IA no contesta en owner.
    assert w.graph.sent == [] and w.llm.calls == [] and w.graph.read == []


async def test_echo_in_agent_joins_the_open_conversation(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply("Hola"), reply("Dale")))
    await send(w, text_payload("hola", "wamid.in1"))
    await send(w, echo_payload(an_echo("wamid.echo1")))
    (conv,) = conversations(sessions)
    assert [(m["role"], m["text"], m.get("person"), m.get("owner")) for m in conv.messages[-1:]] == [
        ("assistant", "Te llamo en un rato", "Dueño", True)]
    (echo,) = messages(sessions, origin="app")
    assert (echo.direction, echo.status, echo.type, echo.conversation_id) == ("out", "sent", "text", conv.id)
    assert w.graph.sent == [(PNID, SEND_TO, "Hola")]     # el eco no dispara respuesta
    # El turno siguiente ve el eco como assistant con nombre.
    await send(w, text_payload("perfecto", "wamid.in2"))
    assert w.llm.calls[-1][0] == "perfecto"
    state = w.engine.store.get(conv.id)
    owner = [m for m in state.messages if m.owner]
    assert len(owner) == 1 and owner[0].person == "Dueño" and owner[0].role == "assistant"


async def test_repeated_echo_is_registered_once(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    await send(w, text_payload("hola", "wamid.in1"))
    payload = echo_payload(an_echo("wamid.echo1"))
    await send(w, payload, copy.deepcopy(payload))
    (conv,) = conversations(sessions)
    assert sum(1 for m in conv.messages if m.get("owner")) == 1
    assert len(messages(sessions, origin="app")) == 1


async def test_echo_without_thread_or_in_owner_only_registers(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    await send(w, echo_payload(an_echo("wamid.echo1")))
    assert conversations(sessions) == [] and len(messages(sessions, origin="app")) == 1

    await send(w, text_payload("hola", "wamid.in1"))
    set_attendance(w, "owner")
    await send(w, echo_payload(an_echo("wamid.echo2")))
    (conv,) = conversations(sessions)
    # El eco en owner no entra a la conversacion (la del turno anterior, en agent).
    assert not any(m.get("owner") for m in conv.messages)
    assert len(messages(sessions, origin="app")) == 2


async def test_echo_completes_a_row_created_by_an_early_status(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    await send(w, status_payload("status_read.json", "wamid.echo1"))
    await send(w, echo_payload(an_echo("wamid.echo1")))
    (row,) = messages(sessions, wamid="wamid.echo1")
    assert (row.direction, row.origin, row.type, row.status) == ("out", "app", "text", "read")


async def test_edit_and_revoke_get_no_reply(sessions):
    w = make_wa(sessions, llm=FakeLLM(reply()))
    for wamid, kind in (("wamid.edit", "edit"), ("wamid.revoke", "revoke")):
        p = copy.deepcopy(fixture("text.json"))
        p["entry"][0]["changes"][0]["value"]["messages"] = [
            {"id": wamid, "from": WA_ID, "timestamp": "1760000000", "type": kind, kind: {"message_id": "x"}}]
        await send(w, p)
    assert w.graph.sent == [] and w.llm.calls == []


# ---------- medios de la respuesta (conversation_media) ----------

JPEG = b"\xff\xd8\xff\xe0foto"
MP4 = b"\x00\x00\x00\x18ftypmp42video"


def save_media(sessions, client_id, conversation_id, *, data=JPEG, mime="image/jpeg",
               caption="La fachada", status="ok", reason=None, expires_days=30) -> tuple[str, str]:
    """Inserta una fila de conversation_media (y su archivo si no esta rechazada), como StoreSink."""
    sha = hashlib.sha256(data).hexdigest()
    if status != "rechazado":
        directory = media_store.client_dir(client_id)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f"{sha}.{media_store.EXT_BY_MIME[mime]}").write_bytes(data)
    now = utcnow()
    row = ConversationMedia(
        id=str(uuid.uuid4()), client_id=client_id, conversation_id=conversation_id,
        turn=1, tool_slug="fotos", tool_revision=1,
        sha256=None if status == "rechazado" else sha,
        mime=None if status == "rechazado" else mime,
        bytes=None if status == "rechazado" else len(data),
        caption=caption, status=status, reason=reason, source_host="cdn.example.com",
        created_at=now, expires_at=now + datetime.timedelta(days=expires_days))
    with sessions() as s:
        s.add(row)
        s.commit()
    return row.id, sha


class MediaRowsLLM(FakeLLM):
    """En cada turno guarda los medios indicados (como si los devolviera una herramienta) y los suma a
    `tools.media`. media: una lista de specs por turno; cada spec es un dict de save_media o un id ya hecho."""
    def __init__(self, *turns, sessions, media=()):
        super().__init__(*turns)
        self.sessions = sessions
        self.media_per_turn = [list(m) for m in media]
        self.turns_media: list[list[str]] = []

    def _turn_media(self, state, tools, specs) -> list[str]:
        if tools is not None:
            specs = specs[:tools.reserve_media(len(specs))]
        ids: list[str] = []
        for spec in specs:
            if isinstance(spec, str):
                media_id = spec
            else:
                media_id, _ = save_media(self.sessions, state.client_id, state.conversation_id, **spec)
            if tools is not None:
                tools.media.append(media_id)
            ids.append(media_id)
        self.turns_media.append(ids)
        return ids

    async def converse(self, workflow, state, user_message, on_message=None, tools=None):
        specs = self.media_per_turn.pop(0) if self.media_per_turn else []
        self._turn_media(state, tools, specs)
        return await super().converse(workflow, state, user_message, on_message, tools=tools)

    @property
    def saved(self) -> list[str]:
        return [media_id for ids in self.turns_media for media_id in ids]


def enable_media_tools(w: Wa) -> Wa:
    """El agente de prueba no tiene herramientas: un TurnTools vacio para que el motor reciba `tools.media`."""
    from app.conversation.models import ToolSettings
    from app.tools.conversation import TurnTools
    from app.tools.runtime import ToolContext

    w.engine.tools.turn = lambda workflow, state, actor: TurnTools(
        specs=[], ctx=ToolContext(channel=state.channel), settings=ToolSettings(),
        _media_reserved=len(state.progress.carry_media))
    return w


async def test_response_with_media_sends_text_then_one_message_per_media(sessions):
    llm = MediaRowsLLM(reply("Mirá estas fotos."), sessions=sessions, media=[[
        {"data": JPEG, "caption": "La fachada"},
        {"data": MP4, "mime": "video/mp4", "caption": "El recorrido"},
    ]])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    await send(w, text_payload("mostrame fotos", "wamid.in1"))

    image_id, video_id = llm.saved
    assert w.graph.log == ["text", "image", "video"]
    assert w.graph.sent == [(PNID, SEND_TO, "Mirá estas fotos.")]
    assert w.graph.images == [(PNID, SEND_TO, "media.up1", "La fachada")]
    assert w.graph.videos == [(PNID, SEND_TO, "media.up2", "El recorrido")]
    assert w.graph.uploaded_meta == [(PNID, "image/jpeg", "image.jpg"), (PNID, "video/mp4", "video.mp4")]
    out = messages(sessions, direction="out")
    assert len(out) == 3
    by_type = {m.type: m for m in out}
    assert set(by_type) == {"text", "image", "video"}
    assert by_type["image"].detail == {"media_id": image_id} and by_type["image"].status == "sent"
    assert by_type["video"].detail == {"media_id": video_id} and by_type["video"].status == "sent"
    (conv,) = conversations(sessions)
    assert conv.messages[-1]["media"] == [image_id, video_id]
    with sessions() as s:
        assert media_store.get(s, w.client_id, image_id).status == "enviado"
        assert media_store.get(s, w.client_id, video_id).status == "enviado"
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "answered"


async def test_media_upload_cache_used_and_renewed(sessions):
    llm = MediaRowsLLM(reply("uno"), reply("dos"), reply("tres"), sessions=sessions,
                       media=[[{"data": JPEG}], [{"data": JPEG}], [{"data": JPEG}]])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    await send(w, text_payload("foto 1", "wamid.m1"))
    await send(w, text_payload("foto 2", "wamid.m2"))
    assert len(w.graph.uploaded) == 1
    assert [i[2] for i in w.graph.images] == ["media.up1", "media.up1"]

    # Pasados los 25 dias, la cache vence y se sube de nuevo.
    with sessions() as s:
        row = s.scalar(select(WaMediaUpload))
        row.uploaded_at = utcnow() - datetime.timedelta(days=26)
        s.commit()
    await send(w, text_payload("foto 3", "wamid.m3"))
    assert len(w.graph.uploaded) == 2
    assert [i[2] for i in w.graph.images] == ["media.up1", "media.up1", "media.up2"]
    with sessions() as s:
        row = s.scalar(select(WaMediaUpload))
        assert row.media_id == "media.up2"
        for media_id in llm.saved:
            assert media_store.get(s, w.client_id, media_id).status == "enviado"


async def test_media_cache_expired_id_reuploaded_once(sessions):
    llm = MediaRowsLLM(reply("uno"), reply("dos"), sessions=sessions,
                       media=[[{"data": JPEG}], [{"data": JPEG}]])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    await send(w, text_payload("foto 1", "wamid.m1"))
    w.graph.fail_image_for["media.up1"] = GraphError("media expired", code=131052, status=400)
    await send(w, text_payload("foto 2", "wamid.m2"))

    assert len(w.graph.uploaded) == 2
    assert [c[2] for c in w.graph.image_calls] == ["media.up1", "media.up1", "media.up2"]
    assert [i[2] for i in w.graph.images] == ["media.up1", "media.up2"]
    assert [m.status for m in messages(sessions, direction="out") if m.type == "image"] == ["sent", "sent"]
    with sessions() as s:
        row = s.scalar(select(WaMediaUpload))
        assert row.media_id == "media.up2"
        assert media_store.get(s, w.client_id, llm.saved[-1]).status == "enviado"


async def test_empty_reply_with_media_still_sends_the_media(sessions):
    llm = MediaRowsLLM(reply(""), sessions=sessions, media=[[{"data": JPEG}]])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    await send(w, text_payload("foto", "wamid.m1"))
    assert w.graph.sent == []
    assert len(w.graph.images) == 1 and w.graph.log == ["image"]
    (out,) = messages(sessions, direction="out")
    assert out.type == "image" and out.detail == {"media_id": llm.saved[0]}
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "answered"


async def test_media_failure_does_not_stop_the_next_media_or_change_answered(sessions, monkeypatch):
    llm = MediaRowsLLM(reply("Mirá."), sessions=sessions, media=[[
        {"data": JPEG, "caption": "Foto"},
        {"data": MP4, "mime": "video/mp4", "caption": "Video"},
    ]])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    w.graph.fail_image_for["media.up1"] = GraphError("rechazado", code=131047, status=400)
    await send(w, text_payload("foto y video", "wamid.m1"))
    image_id, video_id = llm.saved
    assert [i[2] for i in w.graph.images] == []      # la imagen fallo
    assert [v[2] for v in w.graph.videos] == ["media.up2"]  # el video salio igual
    out = {m.type: m for m in messages(sessions, direction="out")}
    assert out["image"].status == "failed" and out["image"].error["code"] == 131047
    assert out["video"].status == "sent"
    with sessions() as s:
        assert media_store.get(s, w.client_id, image_id).status == "fallido"
        assert media_store.get(s, w.client_id, video_id).status == "enviado"
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "answered"


async def test_voice_note_reply_then_media(sessions, monkeypatch):
    from .test_whatsapp_audio import FakeAudio

    monkeypatch.setattr(settings, "wa_audio_reply", "mirror")
    a = FakeAudio("quiero un turno")
    llm = MediaRowsLLM(reply("Perfecto, te anoto."), sessions=sessions, media=[[{"data": JPEG, "caption": "Mapa"}]])
    w = enable_media_tools(make_wa(sessions, llm=llm, audio=a))
    await send(w, fixture("audio.json"))

    assert w.graph.log == ["audio", "image"]
    assert w.graph.audios == [(PNID, SEND_TO, "media.up1", True)]
    assert w.graph.images == [(PNID, SEND_TO, "media.up2", "Mapa")]
    assert w.graph.uploaded_meta[1] == (PNID, "image/jpeg", "image.jpg")
    (conv,) = conversations(sessions)
    assert conv.messages[-1]["media"] == llm.saved
    with sessions() as s:
        assert media_store.get(s, w.client_id, llm.saved[0]).status == "enviado"
    (inb,) = messages(sessions, direction="in")
    assert inb.status == "answered"


async def test_retract_keeps_and_sends_the_media_from_the_retracted_turn(sessions):
    started, gate = asyncio.Event(), asyncio.Event()

    class SlowMediaLLM(MediaRowsLLM):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.paused = False

        async def converse(self, workflow, state, user_message, on_message=None, tools=None):
            if not self.paused:
                self.paused = True
                started.set()
                await gate.wait()
            return await super().converse(workflow, state, user_message, on_message, tools=tools)

    llm = SlowMediaLLM(reply("vieja"), reply("combinada"), sessions=sessions, media=[
        [{"data": JPEG, "caption": "Foto 1"}],
        [{"data": MP4, "mime": "video/mp4", "caption": "Video 2"}],
    ])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    w.service.handle_payload(text_payload("hola", "wamid.a"))
    await asyncio.wait_for(started.wait(), 1)
    w.service.handle_payload(text_payload("quiero un turno", "wamid.b"))
    gate.set()
    await w.service.drain()

    assert [c[0] for c in w.llm.calls] == ["hola", "hola\nquiero un turno"]
    assert w.graph.log == ["text", "image", "video"]
    assert w.graph.sent == [(PNID, SEND_TO, "combinada")]
    assert [i[3] for i in w.graph.images] == ["Foto 1"]
    assert [v[3] for v in w.graph.videos] == ["Video 2"]
    (conv,) = conversations(sessions)
    assert conv.messages[-1]["media"] == llm.saved
    with sessions() as s:
        for media_id in llm.saved:
            assert media_store.get(s, w.client_id, media_id).status == "enviado"
    inb = messages(sessions, direction="in")
    assert len(inb) == 2 and {m.status for m in inb} == {"answered"}


async def test_text_arriving_while_the_llm_answers_does_not_duplicate_media(sessions):
    """El turno rehecho no repite los medios del primero (mismo sha256) ni pasa de 5 entre los dos intentos."""
    started, gate = asyncio.Event(), asyncio.Event()

    class SlowMediaLLM(MediaRowsLLM):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.paused = False

        async def converse(self, workflow, state, user_message, on_message=None, tools=None):
            if not self.paused:
                self.paused = True
                started.set()
                await gate.wait()
            return await super().converse(workflow, state, user_message, on_message, tools=tools)

    def photo(n):
        return b"\xff\xd8Foto" + n.to_bytes(2, "big")

    llm = SlowMediaLLM(reply("vieja"), reply("combinada"), sessions=sessions, media=[
        [{"data": photo(1), "caption": "A"}, {"data": photo(2), "caption": "B"},
         {"data": photo(3), "caption": "C"}],
        [{"data": photo(1), "caption": "A"}, {"data": photo(2), "caption": "B"},
         {"data": photo(4), "caption": "D"}, {"data": photo(5), "caption": "E"},
         {"data": photo(6), "caption": "F"}],
    ])
    w = enable_media_tools(make_wa(sessions, llm=llm))
    w.service.handle_payload(text_payload("hola", "wamid.a"))
    await asyncio.wait_for(started.wait(), 1)
    w.service.handle_payload(text_payload("quiero un turno", "wamid.b"))
    gate.set()
    await w.service.drain()

    assert [c[0] for c in w.llm.calls] == ["hola", "hola\nquiero un turno"]
    captions = [i[3] for i in w.graph.images]
    assert captions == ["A", "B", "C"] and len(captions) <= 5 and len(set(captions)) == len(captions)
    (conv,) = conversations(sessions)
    assert conv.messages[-1]["media"] == llm.turns_media[0]
