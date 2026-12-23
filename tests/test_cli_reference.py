"""make agents-reference: pasa a los agentes de atentina el prompt, el primer mensaje, las variables y el analisis de la
referencia sin tocar el resto de su version vigente."""
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from app.config import settings
from app.conversation.variables import RESERVED
from app.agents.templates import reference_data
from app.cli import _client, agents_reference, knowledge_reindex, reference_merge, seed
from app.db import utcnow
from app.models import (
    Agent,
    AgentVersion,
    Client,
    InferenceModel,
    InferenceServer,
    KnowledgeBase,
    KnowledgeEntry,
    KnowledgeGap,
)
from app.services import agents as agent_service
from app.services import knowledge
from app.whatsapp import crypto

SLUG = "atentina_comercial"


def agent_of(s, client_slug="atentina", slug=SLUG) -> Agent:
    return s.scalar(select(Agent).join(Client, Client.id == Agent.client_id)
                    .where(Client.slug == client_slug, Agent.slug == slug))


def versions(s, agent) -> int:
    return s.query(AgentVersion).filter_by(agent_id=agent.id).count()


@pytest.fixture
def old(sessions, monkeypatch):
    """atentina con sus agentes sembrados, y el comercial editado a mano: prompt viejo, otra voz, grabacion y email."""
    monkeypatch.delenv("ANURA_DID", raising=False)
    with sessions() as s:
        seed(s)
        agent = agent_of(s)
        edited = {**agent.definition, "prompt": "Prompt viejo.", "first_message": "Hola viejo.",
                  "record_audio": True,
                  "agent": {**agent.definition["agent"], "voice": "belen"}}
        edited.pop("variables", None)
        agent_service.update_definition(s, agent, edited, None)
        # Otro cliente con un agente del mismo slug: no se toca.
        other = _client(s, "otro")
        agent_service.create_agent(s, other, name="Comercial", slug=SLUG, description="x",
                                   definition={**reference_data(SLUG), "prompt": "Del otro cliente."},
                                   template_id=None, user_id=None)
        s.commit()
    return sessions


def test_dry_run_shows_the_diff_and_writes_nothing(old, capsys):
    with old() as s:
        before = agent_of(s)
        version, count = before.version, versions(s, before)
        assert agents_reference(s, apply=False, slug=SLUG) == 1
        s.rollback()
        after = agent_of(s)
        assert (after.version, versions(s, after), after.definition["prompt"]) == (version, count, "Prompt viejo.")
    out = capsys.readouterr().out
    assert "-    Prompt viejo." in out and "+    # Identidad" in out and "sin --apply" in out


def test_apply_replaces_the_content_and_keeps_the_rest(old):
    ref = reference_data(SLUG)
    with old() as s:
        version = agent_of(s).version
        assert agents_reference(s, apply=True, slug=SLUG) == 1
        agent = agent_of(s)
        d = agent.definition
        assert agent.version == version + 1 and versions(s, agent) == version + 1
        assert d["prompt"] == ref["prompt"] and d["first_message"] == ref["first_message"]
        assert [f["name"] for f in d["analysis"]["fields"]] == [f["name"] for f in ref["analysis"]["fields"]]
        assert [v["name"] for v in d["variables"]] == [v["name"] for v in ref["variables"]]
        # Lo que el cliente edito, intacto.
        assert d["agent"]["voice"] == "belen" and d["record_audio"] is True


def test_second_run_does_nothing(old, capsys):
    with old() as s:
        agents_reference(s, apply=True, slug=SLUG)
        version = agent_of(s).version
        assert agents_reference(s, apply=True) == 0
        assert agent_of(s).version == version
    assert "ya es igual" in capsys.readouterr().out


def test_other_client_with_the_same_slug_is_not_touched(old):
    with old() as s:
        agents_reference(s, apply=True)
        other = agent_of(s, "otro")
        assert other.definition["prompt"] == "Del otro cliente." and other.version == 1


def test_only_reference_agents_and_unknown_slug(old):
    with old() as s, pytest.raises(SystemExit):
        agents_reference(s, apply=False, slug="loadtest")


def test_merge_keeps_tools_handoff_and_workflows():
    ref = reference_data("landing_turnos")
    current = {"id": "turnos", "version": 3, "agent": {"name": "Viejo", "language": "es-AR", "voice": "lucia"},
               "prompt": "x", "first_message": "y", "tools": [{"tool": "agendar"}], "handoff": {"areas": []},
               "workflows": {"pre_call": {"tool": "buscar"}}, "llm": {"stages": [{"from_turn": 1}]},
               "analysis": {"fields": []}, "first_message_audio": True, "first_message_delay_ms": 900}
    merged = reference_merge(current, ref)
    assert merged["prompt"] == ref["prompt"] and merged["agent"] == {**ref["agent"], "voice": "lucia"}
    assert {k: merged[k] for k in ("tools", "handoff", "workflows", "llm", "first_message_audio",
                                   "first_message_delay_ms")} == {k: current[k] for k in (
        "tools", "handoff", "workflows", "llm", "first_message_audio", "first_message_delay_ms")}


MINE = ("atentina_comercial", "berlin_signup", "demo_booking", "sales_discovery",
        "landing_cobranzas", "landing_reclamos", "landing_turnos")


@pytest.mark.parametrize("rid", MINE)
def test_reference_is_written_in_the_current_form(rid):
    """Reescritos a mano: sin claves viejas, con el prompt por secciones y cada {{variable}} declarada o del sistema."""
    import re

    from app.agents.templates import load_reference
    from app.conversation import legacy
    data = reference_data(rid)
    assert not legacy.is_legacy(data) and not {"objective", "conversation", "knowledge", "fields", "completion"} & set(data)
    assert "role" not in data["agent"] and data["first_message"]
    assert all(f"# {title}" in data["prompt"] for title in ("Identidad", "Objetivo", "Datos a obtener", "Cómo conversar",
                                                           "Información", "Cierre"))
    used = set(re.findall(r"\{\{\s*([\w.]+)\s*\}\}", data["prompt"] + data["first_message"]))
    declared = {v["name"] for v in data.get("variables", [])}
    assert all(name in declared or name.startswith("call.") or name in RESERVED for name in used)
    wf = load_reference(rid)
    assert wf.analysis_fields
    assert all("question" not in f.model_dump() for f in wf.analysis_fields.values())


def _pending_client(sessions, slug: str):
    with sessions() as s:
        client = _client(s, slug)
        base = KnowledgeBase(client_id=client.id, slug="info", name="Info")
        s.add(base)
        s.flush()
        s.add(KnowledgeEntry(base_id=base.id, client_id=client.id, title="Uno", content="Texto uno", source="manual"))
        s.add(KnowledgeEntry(base_id=base.id, client_id=client.id, title="Dos", content="Texto dos", source="manual"))
        s.commit()
        return client.id


def test_knowledge_reindex_corre_rondas_hasta_vaciar(sessions, capsys, monkeypatch):
    cid = _pending_client(sessions, "qa-reindex")
    esperas: list[float] = []

    async def sin_espera(segundos: float) -> None:
        esperas.append(segundos)

    monkeypatch.setattr(knowledge, "_sleep", sin_espera)
    with sessions() as s:
        knowledge_reindex(s)
    assert "2 textos reembebidos" in capsys.readouterr().out
    assert esperas == [pytest.approx(1.0)]
    with sessions() as s:
        rows = list(s.scalars(select(KnowledgeEntry).where(KnowledgeEntry.client_id == cid)))
        assert len(rows) == 2 and all(e.embedding is not None and e.embedding_model for e in rows)


def test_knowledge_reindex_corta_a_las_tres_rondas_sin_avance(sessions, capsys, monkeypatch):
    cid = _pending_client(sessions, "qa-reindex-stall")
    assert cid
    llamadas = []
    esperas = []

    async def falso(*a, **k):
        llamadas.append(1)
        return 0, True

    async def sin_espera(segundos: float) -> None:
        esperas.append(segundos)

    monkeypatch.setattr(knowledge, "embed_pending", falso)
    monkeypatch.setattr(knowledge, "_sleep", sin_espera)
    with sessions() as s:
        knowledge_reindex(s)
    assert len(llamadas) == 3 and len(esperas) == 2
    assert "0 textos reembebidos" in capsys.readouterr().out


def test_knowledge_reindex_usa_el_default_de_la_db_y_es_idempotente(sessions, capsys, monkeypatch):
    """F1: con default de la DB distinto del .env (proceso CLI nuevo), usa el de la DB en la primera corrida
    y a la segunda no reembebe nada aunque el catálogo se cargue en un hilo que no corre."""
    from app.llm import catalog as catalog_module
    from app.llm import embeddings as embeddings_module
    from app.llm.catalog import DbCatalog, set_catalog

    monkeypatch.setattr(DbCatalog, "_loop", lambda self: None)
    monkeypatch.setattr(catalog_module, "get_sessionmaker", lambda: sessions)
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    monkeypatch.setattr(settings, "embeddings_model", "env-old-model")
    monkeypatch.setattr(settings, "embeddings_api_key", "sk-env")
    db_fp = "atentina:qa-embed-e3b:qa-embed-e3c"
    with sessions() as s:
        client = _client(s, "qa-f1")
        base = KnowledgeBase(client_id=client.id, slug="info", name="Info")
        s.add(base)
        server = InferenceServer(name="qa-server", kind="openai_compatible",
                                 base_url="http://emb.test/v1", api_key_enc=crypto.encrypt("sk-db-key"),
                                 last4="key", enabled=True)
        s.add(server)
        s.flush()
        s.add(InferenceModel(slug="qa-embed-e3b", label="qa", description="", server_id=server.id,
                             model="qa-embed-e3c", task="embedding", query_prefix="", is_default=True,
                             enabled=True))
        for i in range(2):
            s.add(KnowledgeEntry(base_id=base.id, client_id=client.id, title=f"Vieja {i}", content="Texto",
                                 source="manual", embedding=b"\x00" * 16, embedding_model=db_fp))
        s.add(KnowledgeEntry(base_id=base.id, client_id=client.id, title="Pendiente", content="Texto",
                             source="manual"))
        s.add(KnowledgeGap(client_id=client.id, question="¿Pendiente?", question_norm="pendiente",
                           occurrences=1, last_seen_at=utcnow(), status="pending"))
        s.commit()
        cid = client.id
    set_catalog(None)
    modelos: list[str] = []
    real_post = embeddings_module._post

    async def spy(emb, batch, timeout, client):
        modelos.append(emb.model)
        return await real_post(emb, batch, timeout, client)

    monkeypatch.setattr(embeddings_module, "_post", spy)
    with sessions() as s:
        knowledge_reindex(s)
    out1 = capsys.readouterr().out
    assert "2 textos reembebidos" in out1
    assert modelos == ["qa-embed-e3c", "qa-embed-e3c"]
    assert "env-old-model" not in modelos
    with sessions() as s:
        rows = list(s.scalars(select(KnowledgeEntry).where(KnowledgeEntry.client_id == cid)))
        assert len(rows) == 3 and {e.embedding_model for e in rows} == {db_fp}
        gap = s.scalar(select(KnowledgeGap).where(KnowledgeGap.client_id == cid))
        assert gap.embedding_model == db_fp
    modelos.clear()
    with sessions() as s:
        knowledge_reindex(s)
    assert "0 textos reembebidos" in capsys.readouterr().out
    assert modelos == []
