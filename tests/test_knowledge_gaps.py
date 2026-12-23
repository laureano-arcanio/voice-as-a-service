"""Huecos de conocimiento (docs/features/CONOCIMIENTO.md, Huecos): esquema y prompt del extractor,
agrupado por texto o embedding, re-análisis, descartados, loadtest, fallas del registro, concurrencia
y API (aislamiento, D2, plan y acciones)."""
import asyncio
import datetime
import json
import os
import threading
import uuid

import pytest
from sqlalchemy import null, select

from app.agents.templates import load_reference, reference_data
from app.config import settings
from app.conversation import analysis
from app.conversation.models import (
    AgentTurn,
    ConversationState,
    KnowledgeGapMention,
    KnowledgeSettings,
    Message,
)
from app.conversation.store import ConversationStore
from app.db import utcnow
from app.llm import embeddings
from app.llm.client import extraction_schema, parse_extraction
from app.llm.prompt import analysis_system_prompt
from app.models import (
    CallMode,
    Client,
    ConversationRow,
    KnowledgeBase,
    KnowledgeEntry,
    KnowledgeGap,
    KnowledgeGapConversation,
    Tier,
)
from app.services import knowledge, knowledge_gaps

from .helpers import FakeLLM, turn_and_extract
from .test_api import V1, admin, client_user, make_client  # noqa: F401  (admin: fixture)
from .voice_harness import seed_call


# ---------- helpers ----------

def _cliente(s, slug: str, max_entries: int | None = 100) -> Client:
    tier = Tier(name=f"tier-{slug}", description="",
                max_knowledge_entries=null() if max_entries is None else max_entries)
    s.add(tier)
    s.flush()
    client = Client(name=slug.title(), slug=slug, tier_id=tier.id)
    s.add(client)
    s.flush()
    return client


def _workflow(gaps: bool = True, instructions: str | None = None,
              bases: tuple[str, ...] = ("info",)):
    wf = load_reference("sales_discovery").model_copy(deep=True)
    block = {"bases": list(bases), "gaps": {"enabled": gaps}}
    if instructions is not None:
        block["gaps"]["instructions"] = instructions
    wf.knowledge = KnowledgeSettings.model_validate(block)
    return wf


def _state(client_id: str) -> ConversationState:
    return ConversationState(conversation_id=str(uuid.uuid4()), agent_id="", client_id=client_id,
                             fields={}, messages=[Message(role="user", text="Hola")])


def _store_and_client(sessions, slug: str = "acme"):
    store = ConversationStore(sessions)
    with sessions() as s:
        c = _cliente(s, slug)
        b = knowledge.create_base(s, c.id, "info", "Info")
        cid, bid = c.id, b.id
        s.commit()
    return store, cid, bid


def _fingerprint(client_id: str) -> str:
    emb = embeddings.resolve(client_id)
    assert isinstance(emb, embeddings.Embedder)
    return emb.fingerprint


def _api_setup(admin, *, slug="acme", max_entries=100, bases=("info",), gaps=True):
    c = make_client(admin, slug=slug, max_knowledge_entries=max_entries)
    cid = c["id"]
    if max_entries != 0:
        for base in bases:
            r = admin.post(f"{V1}/clients/{cid}/knowledge-bases",
                           json={"slug": base, "name": base.title()})
            assert r.status_code == 201, r.text
    definition = reference_data("sales_discovery")
    definition["knowledge"] = {"bases": list(bases), "gaps": {"enabled": gaps}}
    r = admin.post(f"{V1}/agents", json={"client_id": cid, "name": "Ventas", "slug": "ventas",
                                         "definition": definition})
    assert r.status_code == 201, r.text
    return c, r.json()


def _gaps(sessions, client_id: str, status: str | None = None):
    with sessions() as s:
        q = select(KnowledgeGap).where(KnowledgeGap.client_id == client_id)
        if status is not None:
            q = q.where(KnowledgeGap.status == status)
        return list(s.scalars(q.order_by(KnowledgeGap.created_at)))


# ---------- esquema y prompt ----------

def test_esquema_y_prompt_sin_bloque_igual_que_hoy():
    base = load_reference("sales_discovery").model_copy(deep=True)
    off = _workflow(gaps=False)
    state = ConversationState(conversation_id="c", agent_id=base.id, fields={})
    assert extraction_schema(off) == extraction_schema(base)
    assert "knowledge_gaps" not in json.dumps(extraction_schema(off))
    assert analysis_system_prompt(off, state) == analysis_system_prompt(base, state)

    on = _workflow(gaps=True, instructions="Huecos con texto propio.")
    schema = extraction_schema(on)
    assert "knowledge_gaps" in schema["properties"] and "knowledge_gaps" in schema["required"]
    item = schema["properties"]["knowledge_gaps"]["items"]
    assert item["required"] == ["question", "kind", "team_answer"]
    assert item["properties"]["kind"]["enum"] == ["sin_respuesta", "derivada", "respondida_por_equipo"]
    assert "maxItems" not in schema["properties"]["knowledge_gaps"]
    prompt = analysis_system_prompt(on, state)
    assert prompt == analysis_system_prompt(base, state) + " Huecos con texto propio."


def test_parse_extraction_valida_y_recorta_huecos():
    valid = [{"question": "¿Pregunta %d?" % i, "kind": "sin_respuesta", "team_answer": None}
             for i in range(6)]
    valid[0] = {"question": "x" * 400, "kind": "respondida_por_equipo", "team_answer": "y" * 2500}
    valid.insert(1, {"question": "sin tipo valido", "kind": "otro", "team_answer": None})
    valid.insert(2, {"question": "   ", "kind": "derivada", "team_answer": None})
    valid.insert(3, {"question": "sin team_answer", "kind": "derivada"})
    content = json.dumps({"fields": {}, "knowledge_gaps": valid})
    result = parse_extraction(content)
    assert len(result.knowledge_gaps) == 5
    first = result.knowledge_gaps[0]
    assert len(first.question) == 300 and len(first.team_answer) == 2000
    assert first.kind == "respondida_por_equipo"
    assert all(g.kind in ("sin_respuesta", "derivada", "respondida_por_equipo") for g in result.knowledge_gaps)
    assert result.knowledge_gaps[4].team_answer is None
    # Sin la propiedad, lista vacia.
    assert parse_extraction(json.dumps({"fields": {}})).knowledge_gaps == []


# ---------- registro: agrupado, re-analisis, loadtest ----------

async def test_tres_conversaciones_mismo_hueco_quedan_una_por_tres(api, admin):
    c, agent = _api_setup(admin)
    cid = c["id"]
    api.llm.turns = [AgentTurn(assistant_message="Chau.", status="completed") for _ in range(3)]
    gap = {"question": "¿Cuánto sale el envío?", "kind": "sin_respuesta", "team_answer": None}
    api.llm.gaps = [[gap], [gap], [gap], [gap]]
    conversations = []
    for i, message in enumerate(("¿Cuánto sale el envío?", "cuanto sale el envio", "¿CUÁNTO SALE EL ENVÍO?")):
        state, _ = api.engine.start_conversation(agent["id"], cid, opening=False)
        await turn_and_extract(api.engine, state.conversation_id, message)
        conversations.append(state.conversation_id)

    rows = _gaps(api.sessions, cid)
    assert len(rows) == 1
    assert rows[0].occurrences == 3 and rows[0].status == "pending"
    with api.sessions() as s:
        links = list(s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.gap_id == rows[0].id)))
    assert {link.conversation_id for link in links} == set(conversations)

    # Re-analizar la primera no duplica: saca su vinculo y lo vuelve a poner.
    await api.engine.analyze(conversations[0], reset=True, kind="reanalisis")
    rows = _gaps(api.sessions, cid)
    assert len(rows) == 1 and rows[0].occurrences == 3
    with api.sessions() as s:
        assert len(list(s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.gap_id == rows[0].id)))) == 3


async def test_reanalizar_reemplaza_y_quita_el_hueco_si_ya_no_esta(api, admin):
    c, agent = _api_setup(admin)
    cid = c["id"]
    api.llm.turns = [AgentTurn(assistant_message="Chau.", status="completed")]
    api.llm.gaps = [[{"question": "¿Tienen estacionamiento?"}], []]
    state, _ = api.engine.start_conversation(agent["id"], cid, opening=False)
    await turn_and_extract(api.engine, state.conversation_id, "¿Tienen estacionamiento?")
    assert len(_gaps(api.sessions, cid)) == 1
    await api.engine.analyze(state.conversation_id, reset=True, kind="reanalisis")
    assert _gaps(api.sessions, cid) == []


async def test_loadtest_no_registra_huecos(api, admin):
    c, agent = _api_setup(admin)
    cid = c["id"]
    api.llm.turns = [AgentTurn(assistant_message="Chau.", status="completed")]
    api.llm.gaps = [[{"question": "¿Tienen estacionamiento?"}]]
    state, _ = api.engine.start_conversation(agent["id"], cid, opening=False,
                                             call={"mode": "loadtest"})
    await turn_and_extract(api.engine, state.conversation_id, "¿Tienen estacionamiento?")
    assert _gaps(api.sessions, cid) == []


async def test_dismissed_no_reabre(sessions):
    store, cid, _ = _store_and_client(sessions)
    wf = _workflow()
    s1, s2 = _state(cid), _state(cid)
    store.save(s1)
    store.save(s2)
    mention = [KnowledgeGapMention(question="¿Hacen entregas?")]
    assert await knowledge_gaps.record(sessions, s1, wf, mention) == 1
    rows = _gaps(sessions, cid)
    assert len(rows) == 1 and rows[0].occurrences == 1
    with sessions() as s:
        gap = s.get(KnowledgeGap, rows[0].id)
        knowledge_gaps.dismiss_gap(s, gap)
        s.commit()
    # Otra conversacion con la misma pregunta: agrega el vinculo pero no reabre ni suma ocurrencia.
    await knowledge_gaps.record(sessions, s2, wf, [KnowledgeGapMention(question="¿HACEN ENTREGAS?")])
    rows = _gaps(sessions, cid)
    assert len(rows) == 1
    assert rows[0].status == "dismissed" and rows[0].occurrences == 1
    with sessions() as s:
        assert knowledge_gaps.pending_count(s, cid) == 0
        assert len(list(s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.gap_id == rows[0].id)))) == 2


async def test_hueco_respondido_suma_ocurrencia_sin_reabrir(sessions):
    """C3: una conversación anterior a la respuesta suma vínculo y ocurrencia al answered sin reabrirlo;
    re-analizar una conversación ya vinculada no suma ni crea un pendiente nuevo."""
    store, cid, bid = _store_and_client(sessions)
    wf = _workflow()
    s1, s2 = _state(cid), _state(cid)
    store.save(s1)
    store.save(s2)
    await knowledge_gaps.record(sessions, s1, wf, [KnowledgeGapMention(question="¿Hacen entregas?")])
    rows = _gaps(sessions, cid)
    assert len(rows) == 1 and rows[0].occurrences == 1
    with sessions() as s:
        gap = s.get(KnowledgeGap, rows[0].id)
        knowledge_gaps.answer_gap(s, gap, s.get(KnowledgeBase, bid), title="¿Hacen entregas?", content="Sí.")
        assert gap.answered_at is not None
        s.commit()
    # Re-analizar la conversación ya vinculada: no agrega vínculo, no suma y no crea otro pendiente.
    await knowledge_gaps.record(sessions, s1, wf, [KnowledgeGapMention(question="¿Hacen entregas?")])
    rows = _gaps(sessions, cid)
    assert len(rows) == 1 and (rows[0].status, rows[0].occurrences) == ("answered", 1)
    # Otra conversación anterior a la respuesta: suma vínculo y ocurrencia sin reabrir.
    await knowledge_gaps.record(sessions, s2, wf, [KnowledgeGapMention(question="¿HACEN ENTREGAS?")])
    rows = _gaps(sessions, cid)
    assert len(rows) == 1 and (rows[0].status, rows[0].occurrences) == ("answered", 2)
    with sessions() as s:
        assert knowledge_gaps.pending_count(s, cid) == 0
        assert len(list(s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.gap_id == rows[0].id)))) == 2


async def test_hueco_respondido_y_reanalisis_por_api(api, admin):
    c, agent = _api_setup(admin)
    cid = c["id"]
    api.llm.turns = [AgentTurn(assistant_message="Chau.", status="completed")]
    gap = {"question": "¿Atienden feriados?", "kind": "sin_respuesta", "team_answer": None}
    api.llm.gaps = [[gap], [gap], [gap]]
    state, _ = api.engine.start_conversation(agent["id"], cid, opening=False)
    await turn_and_extract(api.engine, state.conversation_id, "¿Atienden feriados?")
    rows = _gaps(api.sessions, cid)
    assert len(rows) == 1 and rows[0].status == "pending"
    r = admin.post(f"{V1}/clients/{cid}/knowledge-gaps/{rows[0].id}/answer",
                   json={"base": "info", "title": "¿Atienden feriados?", "content": "No."})
    assert r.status_code == 200, r.text
    action_entry_id = r.json()["entry_id"]
    # Re-analizar la conversación vieja no deja pendientes nuevos; el respondido sigue con su ocurrencia.
    await api.engine.analyze(state.conversation_id, reset=True, kind="reanalisis")
    rows = _gaps(api.sessions, cid)
    assert len(rows) == 1 and (rows[0].status, rows[0].occurrences) == ("answered", 1)
    assert _gaps(api.sessions, cid, status="pending") == []
    # Una conversación nueva (posterior a la respuesta) con la misma pregunta reabre el hueco.
    api.llm.turns = [AgentTurn(assistant_message="Chau.", status="completed")]
    state2, _ = api.engine.start_conversation(agent["id"], cid, opening=False)
    await turn_and_extract(api.engine, state2.conversation_id, "¿ATIENDEN FERIADOS?")
    rows = _gaps(api.sessions, cid)
    assert len(rows) == 1
    assert (rows[0].status, rows[0].occurrences) == ("pending", 2)
    assert rows[0].entry_id == action_entry_id and rows[0].answered_at is not None
    assert len(_gaps(api.sessions, cid, status="answered")) == 0


async def test_hueco_respondido_vuelve_con_la_conversacion_posterior(sessions):
    store, cid, bid = _store_and_client(sessions)
    wf = _workflow()
    s1 = _state(cid)
    store.save(s1)
    await knowledge_gaps.record(sessions, s1, wf, [KnowledgeGapMention(question="¿Hacen envíos?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        entry = knowledge_gaps.answer_gap(s, gap, s.get(KnowledgeBase, bid),
                                          title="¿Hacen envíos?", content="Sí.")
        s.commit()
        entry_id, answered_at = entry.id, gap.answered_at
    assert answered_at is not None
    # Conversación nueva posterior a la respuesta.
    s2 = _state(cid)
    store.save(s2)
    with sessions() as s:
        conv = s.get(ConversationRow, s2.conversation_id)
        conv.created_at = answered_at + datetime.timedelta(seconds=1)
        s.commit()
    await knowledge_gaps.record(sessions, s2, wf,
                                [KnowledgeGapMention(question="¿Hacen envíos?", team_answer="Sí, a todo el país.")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.status == "pending" and gap.occurrences == 2
        assert gap.entry_id == entry_id and gap.answered_at == answered_at
        assert gap.team_answer == "Sí, a todo el país."
        links = list(s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.gap_id == gap.id)))
        assert {link.conversation_id for link in links} == {s1.conversation_id, s2.conversation_id}
    # Re-analizar la conversación nueva no duplica ni suma; re-analizar la vieja deja todo igual.
    for state in (s2, s1):
        await knowledge_gaps.record(sessions, state, wf, [KnowledgeGapMention(question="¿HACEN ENVÍOS?")])
        with sessions() as s:
            rows = list(s.scalars(select(KnowledgeGap).where(KnowledgeGap.client_id == cid)))
            assert len(rows) == 1
            gap = rows[0]
            assert (gap.status, gap.occurrences, gap.entry_id, gap.answered_at) == (
                "pending", 2, entry_id, answered_at)
            assert len(list(s.scalars(select(KnowledgeGapConversation).where(
                KnowledgeGapConversation.gap_id == gap.id)))) == 2


async def test_hueco_respondido_reabre_con_500_pendientes(sessions):
    store, cid, bid = _store_and_client(sessions)
    wf = _workflow()
    answered_at = utcnow() - datetime.timedelta(hours=1)
    with sessions() as s:
        base = s.get(KnowledgeBase, bid)
        entry = knowledge.create_entry(s, base, title="¿Tienen estacionamiento?", content="Sí.", embed=False)
        for i in range(knowledge_gaps.MAX_PENDING_GAPS):
            s.add(KnowledgeGap(client_id=cid, question=f"¿Pregunta {i}?", question_norm=f"pregunta {i}",
                               occurrences=1, last_seen_at=utcnow(), status="pending"))
        gap = KnowledgeGap(client_id=cid, question="¿Tienen estacionamiento?",
                           question_norm=knowledge_gaps.norm_question("¿Tienen estacionamiento?"),
                           occurrences=1, last_seen_at=answered_at,
                           status="answered", entry_id=entry.id, answered_at=answered_at)
        s.add(gap)
        s.commit()
        entry_id, gap_id = entry.id, gap.id
    s2 = _state(cid)
    store.save(s2)
    await knowledge_gaps.record(sessions, s2, wf,
                                [KnowledgeGapMention(question="¿Tienen estacionamiento?")])
    with sessions() as s:
        gap = s.get(KnowledgeGap, gap_id)
        assert gap.status == "pending" and gap.occurrences == 2
        assert gap.entry_id == entry_id and gap.answered_at == answered_at
        assert knowledge_gaps.pending_count(s, cid) == knowledge_gaps.MAX_PENDING_GAPS + 1


async def test_responder_de_nuevo_pisa_entry_id_y_answered_at(sessions):
    store, cid, bid = _store_and_client(sessions)
    wf = _workflow()
    s1 = _state(cid)
    store.save(s1)
    await knowledge_gaps.record(sessions, s1, wf, [KnowledgeGapMention(question="¿Hacen envíos?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        first = knowledge_gaps.answer_gap(s, gap, s.get(KnowledgeBase, bid),
                                          title="¿Hacen envíos?", content="Sí.")
        gap.answered_at = utcnow() - datetime.timedelta(hours=1)
        s.commit()
        first_id, old_answered_at = first.id, gap.answered_at
    s2 = _state(cid)
    store.save(s2)
    await knowledge_gaps.record(sessions, s2, wf, [KnowledgeGapMention(question="¿Hacen envíos?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.status == "pending" and gap.entry_id == first_id and gap.answered_at == old_answered_at
        second = knowledge_gaps.answer_gap(s, gap, s.get(KnowledgeBase, bid),
                                           title="¿Hacen envíos?", content="Sí, a todo el país.")
        s.commit()
        assert gap.status == "answered" and gap.entry_id == second.id != first_id
        assert gap.answered_at > old_answered_at


async def test_dismissed_no_reabre_con_conversacion_nueva(sessions):
    store, cid, _ = _store_and_client(sessions)
    wf = _workflow()
    s1 = _state(cid)
    store.save(s1)
    await knowledge_gaps.record(sessions, s1, wf, [KnowledgeGapMention(question="¿Hacen entregas?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        knowledge_gaps.dismiss_gap(s, gap)
        s.commit()
    s2 = _state(cid)
    store.save(s2)
    await knowledge_gaps.record(sessions, s2, wf, [KnowledgeGapMention(question="¿HACEN ENTREGAS?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.status == "dismissed" and gap.occurrences == 1
        assert len(list(s.scalars(select(KnowledgeGapConversation).where(
            KnowledgeGapConversation.gap_id == gap.id)))) == 2


# ---------- embeddings: similar_entry_id, embed_pending y reindex ----------

async def test_similar_entry_id_con_embeddings(sessions, hash_embeddings):
    store, cid, _ = _store_and_client(sessions)
    wf = _workflow()
    with sessions() as s:
        base = knowledge.get_base(s, cid, "info")
        entry = knowledge.create_entry(s, base, title="¿Hacen envíos?", content="", embed=True)
        entry_id = entry.id
        s.commit()
    state = _state(cid)
    store.save(state)
    await knowledge_gaps.record(sessions, state, wf,
                                [KnowledgeGapMention(question="¿Hacen envíos?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.similar_entry_id == entry_id
        assert gap.embedding is not None and gap.embedding_model == _fingerprint(cid)


async def test_embed_pending_completa_huecos_y_otra_huella(sessions, hash_embeddings, monkeypatch):
    store, cid, _ = _store_and_client(sessions)
    state = _state(cid)
    store.save(state)
    # Sin default de embeddings: el hueco queda sin embedding.
    key = settings.embeddings_api_key
    monkeypatch.setattr(settings, "embeddings_api_key", "")
    await knowledge_gaps.record(sessions, state, _workflow(),
                                [KnowledgeGapMention(question="¿Tienen factura?")])
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.embedding is None and gap.embedding_model is None
    monkeypatch.setattr(settings, "embeddings_api_key", key)
    assert await knowledge.embed_pending(sessions) == (1, False)
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.embedding is not None and gap.embedding_model == _fingerprint(cid)
        gap.embedding_model = "otro/modelo"
        s.commit()
    assert await knowledge.embed_pending(sessions) == (1, False)
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.embedding_model == _fingerprint(cid)


async def test_preguntas_de_huecos_llevan_prefijo_y_huella_actual(sessions, hash_embeddings, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_query_prefix", "Instruct: x\nQuery: ")
    store, cid, _ = _store_and_client(sessions)
    state = _state(cid)
    store.save(state)
    await knowledge_gaps.record(sessions, state, _workflow(),
                                [KnowledgeGapMention(question="¿Atienden feriados?")])
    assert hash_embeddings.calls[-1][0] == ["Instruct: x\nQuery: ¿Atienden feriados?"]
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.embedding_model == _fingerprint(cid)


async def test_huecos_de_otra_huella_no_se_comparan_por_vector(sessions, hash_embeddings):
    """Una pregunta parecida contra un hueco de otra huella cae a question_norm (no compara vectores)."""
    store, cid, _ = _store_and_client(sessions)
    wf = _workflow()
    s1, s2 = _state(cid), _state(cid)
    store.save(s1)
    store.save(s2)
    await knowledge_gaps.record(sessions, s1, wf, [KnowledgeGapMention(question="¿Hacen envíos?")])
    nueva = "¿Hacen envíos al interior?"
    with sessions() as s:
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        gap.embedding = hash_embeddings.vectors([nueva])[0].tobytes()
        gap.embedding_model = "otra/huella"
        s.commit()
    # Mismo texto normalizado: igual lo encuentra por question_norm.
    await knowledge_gaps.record(sessions, s2, wf, [KnowledgeGapMention(question="¿Hacen envíos?")])
    assert len(_gaps(sessions, cid)) == 1
    # Texto distinto con el vector idéntico en otra huella: no lo junta (la huella no es la actual).
    s3 = _state(cid)
    store.save(s3)
    await knowledge_gaps.record(sessions, s3, wf, [KnowledgeGapMention(question=nueva)])
    assert len(_gaps(sessions, cid)) == 2


def test_coseno_de_largos_distintos_da_menos_uno():
    import numpy as np
    assert knowledge_gaps._cosine(np.ones(4, dtype=np.float32), np.ones(8, dtype=np.float32)) == -1.0


# ---------- fallas del registro no rompen el analisis ----------

def test_falla_del_registro_no_cambia_analysis_status(api, admin, monkeypatch):
    c, agent = _api_setup(admin)
    cid = c["id"]
    conversation_id = seed_call(api, agent["id"], cid, CallMode.entrante, "+5493514440000")
    state = api.engine.store.get(conversation_id)
    state.messages.append(Message(role="user", text="¿Tienen factura?"))
    api.engine.store.save(state)
    with api.sessions() as s:
        row = s.get(ConversationRow, conversation_id)
        row.analysis_status, row.analysis_next_at = "pending", utcnow()
        s.commit()
    api.llm.extractions = [{"contact_name": "Juan"}]
    api.llm.gaps = [[{"question": "¿Tienen factura?"}]]

    async def boom(*a, **k):
        raise RuntimeError("base caida")

    monkeypatch.setattr(knowledge_gaps, "record", boom)
    status = asyncio.run(analysis.run_analysis(api.sessions, api.engine, conversation_id))
    assert status == "done"
    with api.sessions() as s:
        row = s.get(ConversationRow, conversation_id)
        assert row.analysis_status == "done" and row.fields["contact_name"] == "Juan"
    assert _gaps(api.sessions, cid) == []


# ---------- concurrencia (Postgres) ----------

@pytest.mark.skipif(not os.getenv("TEST_DB_DSN"), reason="TEST_DB_DSN (Postgres) no definido")
def test_dos_record_concurrentes_dejan_uno(store, monkeypatch):
    with store.sessions() as s:
        c = _cliente(s, "acme")
        cid = c.id
        s.commit()
    states = [_state(cid), _state(cid)]
    for state in states:
        store.save(state)

    barrier = threading.Barrier(2)

    async def embed_juntos(questions):
        barrier.wait(timeout=5)
        return [None] * len(questions)

    monkeypatch.setattr(knowledge_gaps, "_embed_questions", embed_juntos)
    errors: list[BaseException] = []

    def run(state, question):
        try:
            asyncio.run(knowledge_gaps.record(store.sessions, state, None,
                                              [KnowledgeGapMention(question=question)]))
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=run, args=(states[0], "¿Tienen estacionamiento?")),
               threading.Thread(target=run, args=(states[1], "¿TIENEN ESTACIONAMIENTO?"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10)
    assert not errors
    with store.sessions() as s:
        rows = list(s.scalars(select(KnowledgeGap).where(KnowledgeGap.client_id == cid)))
        links = list(s.scalars(select(KnowledgeGapConversation)))
    assert len(rows) == 1 and rows[0].occurrences == 2 and len(links) == 2


# ---------- API ----------

def _insert_gap(api, client_id: str, question: str, *, base_id: str | None = None,
                occurrences: int = 1, team_answer: str | None = None,
                similar_entry_id: str | None = None, conversations=("conv-1",),
                agent_id: str | None = None, status: str = "pending",
                entry_id: str | None = None, answered_at=None) -> str:
    with api.sessions() as s:
        gap = KnowledgeGap(client_id=client_id, agent_id=agent_id, base_id=base_id, question=question,
                           question_norm=knowledge_gaps.norm_question(question),
                           team_answer=team_answer, occurrences=occurrences, last_seen_at=utcnow(),
                           status=status, similar_entry_id=similar_entry_id, entry_id=entry_id,
                           answered_at=answered_at)
        s.add(gap)
        s.flush()
        base_time = utcnow()
        for i, conv in enumerate(conversations):
            s.add(KnowledgeGapConversation(gap_id=gap.id, conversation_id=conv, excerpt=question,
                                           created_at=base_time + datetime.timedelta(seconds=i)))
        s.commit()
        return gap.id


def _base_and_entry(api, admin, cid: str, *, title="Horarios", content="De 9 a 18"):
    base = admin.post(f"{V1}/clients/{cid}/knowledge-bases",
                      json={"slug": "info", "name": "Info"})
    assert base.status_code == 201, base.text
    e = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                   json={"title": title, "content": content})
    assert e.status_code == 201, e.text
    return base.json()["id"], e.json()["id"]


def test_api_huecos_listar_responder_fusionar_y_descartar(api, admin):
    c = make_client(admin, slug="acme", max_knowledge_entries=100)
    cid = c["id"]
    base_id, entry_id = _base_and_entry(api, admin, cid)
    gap_id = _insert_gap(api, cid, "¿Atienden los sábados?", base_id=base_id, occurrences=3,
                         team_answer="Sí, de 9 a 13", similar_entry_id=entry_id,
                         conversations=("conv-1", "conv-2"))
    dismissed_id = _insert_gap(api, cid, "¿Tienen cafetería?", base_id=base_id)

    page = admin.get(f"{V1}/clients/{cid}/knowledge-gaps").json()
    assert page["total"] == 2 and page["pending"] == 2
    item = next(x for x in page["items"] if x["id"] == gap_id)
    assert item["occurrences"] == 3 and item["team_answer"] == "Sí, de 9 a 13"
    assert item["base"] == "info"
    assert item["similar_entry"] == {"id": entry_id, "base": "info", "title": "Horarios"}
    assert item["answered_at"] is None and item["answered_entry"] is None
    assert [x["conversation_id"] for x in item["conversations"]] == ["conv-2", "conv-1"]
    assert [x["id"] for x in page["items"]][0] == gap_id   # por ocurrencias

    # Responder crea la entrada (source=gap) con la base y respuesta dadas.
    r = admin.post(f"{V1}/clients/{cid}/knowledge-gaps/{gap_id}/answer",
                   json={"base": "info", "title": "¿Atienden los sábados?", "content": "De 9 a 13"})
    assert r.status_code == 200, r.text
    action = r.json()
    assert action["gap_id"] == gap_id and action["status"] == "answered" and action["entry_id"]
    entries = admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["items"]
    created = next(x for x in entries if x["id"] == action["entry_id"])
    assert created["source"] == "gap" and created["content"] == "De 9 a 13"
    # El hueco respondido trae answered_at y la entrada que lo resolvió.
    all_rows = admin.get(f"{V1}/clients/{cid}/knowledge-gaps", params={"status": "all"}).json()
    answered = next(x for x in all_rows["items"] if x["id"] == gap_id)
    assert answered["answered_at"] is not None and answered["status"] == "answered"
    assert answered["answered_entry"] == {
        "id": action["entry_id"], "title": "¿Atienden los sábados?", "base": "info",
        "enabled": True, "in_agent": False}
    # Ya respondido: 409.
    r = admin.post(f"{V1}/clients/{cid}/knowledge-gaps/{gap_id}/answer",
                   json={"base": "info", "content": "otra"})
    assert (r.status_code, r.json()["code"]) == (409, "knowledge_gap_not_pending")

    # Fusionar con una entrada existente y actualizar el contenido.
    r = admin.post(f"{V1}/clients/{cid}/knowledge-gaps/{dismissed_id}/merge",
                   json={"entry_id": entry_id, "content": "De 9 a 13 los sábados"})
    assert r.status_code == 200 and r.json()["entry_id"] == entry_id
    updated = admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["items"]
    assert next(x for x in updated if x["id"] == entry_id)["content"] == "De 9 a 13 los sábados"

    # Descartar uno nuevo.
    other_id = _insert_gap(api, cid, "¿Trabajan con factura A?")
    r = admin.post(f"{V1}/clients/{cid}/knowledge-gaps/{other_id}/dismiss")
    assert r.status_code == 200 and r.json()["status"] == "dismissed"
    page = admin.get(f"{V1}/clients/{cid}/knowledge-gaps").json()
    assert page["items"] == [] and page["pending"] == 0
    all_rows = admin.get(f"{V1}/clients/{cid}/knowledge-gaps", params={"status": "all"}).json()
    assert all_rows["total"] == 3 and all_rows["pending"] == 0


def test_api_huecos_respuesta_opcional_y_usuario(api, admin):
    c = make_client(admin, slug="acme", max_knowledge_entries=100)
    cid = c["id"]
    base_id, _ = _base_and_entry(api, admin, cid)
    gap_id = _insert_gap(api, cid, "¿Hacen envío express?", base_id=base_id)
    user = client_user(api, admin, c, email="ana@acme.com", client_role="user")
    r = user.post(f"{V1}/clients/{cid}/knowledge-gaps/{gap_id}/answer", json={"base": "info"})
    assert r.status_code == 200, r.text
    entry = next(x for x in admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["items"]
                 if x["id"] == r.json()["entry_id"])
    assert entry["title"] == "¿Hacen envío express?" and entry["content"] == "" and entry["source"] == "gap"


def test_api_huecos_otro_cliente_404_y_soporte(api, admin):
    acme = make_client(admin, slug="acme", max_knowledge_entries=100)
    other = make_client(admin, slug="otra", max_knowledge_entries=100)
    base_id, entry_id = _base_and_entry(api, admin, acme["id"])
    gap_id = _insert_gap(api, acme["id"], "¿Dan estacionamiento?", base_id=base_id)
    user = client_user(api, admin, other, email="otra@otra.com")
    assert user.get(f"{V1}/clients/{acme['id']}/knowledge-gaps").status_code == 404
    assert user.post(f"{V1}/clients/{acme['id']}/knowledge-gaps/{gap_id}/answer",
                     json={"base": "info", "content": "x"}).status_code == 404
    assert user.post(f"{V1}/clients/{acme['id']}/knowledge-gaps/{gap_id}/merge",
                     json={"entry_id": entry_id}).status_code == 404
    assert user.post(f"{V1}/clients/{acme['id']}/knowledge-gaps/{gap_id}/dismiss").status_code == 404

    # Soporte (D2): un admin entrando como el cliente responde el hueco.
    support = {"X-Atentina-Client": acme["id"]}
    r = admin.post(f"{V1}/clients/{acme['id']}/knowledge-gaps/{gap_id}/answer",
                   json={"base": "info", "content": "Sí, en el subsuelo"}, headers=support)
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "answered"


def test_api_answered_entry_desactivada_fuera_del_agente_y_borrada(api, admin):
    c, agent = _api_setup(admin)
    cid = c["id"]
    assert admin.post(f"{V1}/clients/{cid}/knowledge-bases",
                      json={"slug": "otra", "name": "Otra"}).status_code == 201
    bases = {b["slug"]: b["id"] for b in admin.get(f"{V1}/clients/{cid}/knowledge-bases").json()}
    e_info = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                        json={"title": "Horario de atención", "content": "De 9 a 18"}).json()["id"]
    e_otra = admin.post(f"{V1}/clients/{cid}/knowledge-bases/otra/entries",
                        json={"title": "Otro dato", "content": "Texto"}).json()["id"]
    e_borrada = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                           json={"title": "Se borra", "content": "Texto"}).json()["id"]
    answered_at = utcnow()
    g_disabled = _insert_gap(api, cid, "¿Horario?", base_id=bases["info"], agent_id=agent["id"],
                             entry_id=e_info, answered_at=answered_at)
    g_outside = _insert_gap(api, cid, "¿Otro dato?", base_id=bases["otra"], agent_id=agent["id"],
                            entry_id=e_otra, answered_at=answered_at)
    g_borrada = _insert_gap(api, cid, "¿Se borra?", base_id=bases["info"], agent_id=agent["id"],
                            entry_id=e_borrada, answered_at=answered_at)
    g_sin_entrada = _insert_gap(api, cid, "¿Sin entrada?", base_id=bases["info"],
                                agent_id=agent["id"], answered_at=answered_at)
    r = admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e_info}", json={"enabled": False})
    assert r.status_code == 200 and r.json()["enabled"] is False
    assert admin.delete(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e_borrada}").status_code == 204

    rows = {x["id"]: x for x in admin.get(f"{V1}/clients/{cid}/knowledge-gaps").json()["items"]}
    assert rows[g_disabled]["answered_entry"] == {
        "id": e_info, "title": "Horario de atención", "base": "info", "enabled": False, "in_agent": True}
    assert rows[g_outside]["answered_entry"] == {
        "id": e_otra, "title": "Otro dato", "base": "otra", "enabled": True, "in_agent": False}
    assert rows[g_borrada]["answered_at"] is not None and rows[g_borrada]["answered_entry"] is None
    assert rows[g_sin_entrada]["answered_entry"] is None
    assert all(x["answered_at"] is not None for x in rows.values())

    # Otro cliente no ve los huecos ajenos y una entrada de otro cliente nunca aparece en su answered_entry.
    other = make_client(admin, "otro", max_knowledge_entries=100)
    user = client_user(api, admin, other, email="otro-cliente@example.com")
    assert user.get(f"{V1}/clients/{other['id']}/knowledge-gaps").json()["items"] == []
    g_cruzado = _insert_gap(api, other["id"], "¿Cruzado?", entry_id=e_otra, answered_at=answered_at)
    items = user.get(f"{V1}/clients/{other['id']}/knowledge-gaps").json()["items"]
    assert [x["id"] for x in items] == [g_cruzado] and items[0]["answered_entry"] is None
    assert "Otro dato" not in str(items)


def test_api_huecos_plan_0_no_responde(api, admin):
    free = make_client(admin, slug="free", max_knowledge_entries=0)
    cid = free["id"]
    gap_id = _insert_gap(api, cid, "¿Tienen precios?")
    r = admin.post(f"{V1}/clients/{cid}/knowledge-gaps/{gap_id}/answer",
                   json={"base": "info", "content": "Sí"})
    assert (r.status_code, r.json()["code"]) == (403, "knowledge_not_in_plan")
