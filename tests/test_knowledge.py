"""Base de conocimiento (app/services/knowledge.py): aislamiento, búsqueda híbrida, tope del plan,
import CSV, caché de matrices, embeddings pendientes y embedder del catálogo. Sin HTTP a un proveedor
real: el POST de `app/llm/embeddings.py` se reemplaza por `HashEmbeddings` con el fixture
`hash_embeddings`; sin el fixture no hay default de embeddings y la búsqueda da error."""
import asyncio
import datetime
import logging
import os

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import null, select

from app.config import settings
from app.db import utcnow
from app.llm import embeddings
from app.llm.catalog import DEFAULT_EMBEDDING_SLUG, DbCatalog, set_catalog
from app.models import (
    Agent,
    Client,
    InferenceModel,
    InferenceServer,
    InferenceServerClient,
    KnowledgeEntry,
    KnowledgeGap,
    KnowledgeSearchMinute,
    Tier,
)
from app.services import knowledge
from app.services.errors import Conflict, Forbidden, Invalid, QuotaExceeded
from app.whatsapp import crypto

from .helpers import HashEmbeddings


def _cliente(s, slug: str, max_entries: int | None) -> Client:
    # None = sin tope; `null()` para que no aplique el server_default 0 (como routers/tiers.py).
    tier = Tier(name=f"tier-{slug}", description="",
                max_knowledge_entries=null() if max_entries is None else max_entries)
    s.add(tier)
    s.flush()
    client = Client(name=slug.title(), slug=slug, tier_id=tier.id)
    s.add(client)
    s.flush()
    return client


def _base(s, client: Client, slug: str = "info", name: str = "Info"):
    return knowledge.create_base(s, client.id, slug, name)


def _fingerprint(client_id: str | None) -> str:
    emb = embeddings.resolve(client_id)
    assert isinstance(emb, embeddings.Embedder)
    return emb.fingerprint


def _entrada(s, base, title, content, h: HashEmbeddings | None = None, *, enabled=True,
             model: str | None = None, embed=False) -> KnowledgeEntry:
    e = knowledge.create_entry(s, base, title=title, content=content, embed=embed)
    if h is not None:
        e.embedding = h.vectors([knowledge._entry_text(e)])[0].tobytes()
        e.embedding_model = model or _fingerprint(base.client_id)
    e.enabled = enabled
    return e


def _catalogo_embedding(sessions, monkeypatch, *, server_key: str = "sk-global-1",
                        model: str = "qwen/emb", slug: str = DEFAULT_EMBEDDING_SLUG,
                        query_prefix: str = "", own: dict[str, str] | None = None,
                        own_under_key: str | None = None) -> DbCatalog:
    """Un DbCatalog con un default de embeddings en un servidor OpenRouter (restringido) y keys propias."""
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    with sessions() as s:
        server = InferenceServer(name="OpenRouter", kind="openrouter", base_url="https://openrouter.ai/api/v1",
                                 api_key_enc=crypto.encrypt(server_key), last4=server_key[-4:], enabled=True)
        s.add(server)
        s.flush()
        s.add(InferenceModel(slug=slug, label="Embeddings", description="", server_id=server.id, model=model,
                             task="embedding", query_prefix=query_prefix, is_default=True, enabled=True))
        for client_id, key in (own or {}).items():
            s.add(InferenceServerClient(server_id=server.id, client_id=client_id,
                                        api_key_enc=crypto.encrypt(key) if key else None))
        s.commit()
        server_id = server.id
    if own_under_key is not None:
        # La fila del cliente se cifra con otra clave: al volver a WA_TOKEN_KEY original queda ilegible.
        original = settings.wa_token_key
        monkeypatch.setattr(settings, "wa_token_key", own_under_key)
        with sessions() as s:
            row = s.scalar(select(InferenceServerClient).where(InferenceServerClient.server_id == server_id))
            row.api_key_enc = crypto.encrypt("sk-roto")
            s.commit()
        monkeypatch.setattr(settings, "wa_token_key", original)
    catalog = DbCatalog(sessions, start=False)
    assert catalog.refresh() is True
    set_catalog(catalog)
    return catalog


# ---------- aislamiento ----------

async def test_aislamiento_entre_clientes(sessions, hash_embeddings):
    with sessions() as s:
        a = _cliente(s, "acme", 100)
        z = _cliente(s, "zulu", 100)
        ba = _base(s, a, "info", "Info")
        bz = _base(s, z, "info", "Info")  # mismo slug, otro cliente
        knowledge.create_entry(s, ba, title="Precios", content="Lista acme", embed=False)
        knowledge.create_entry(s, bz, title="Precios", content="Lista zulu", embed=False)
        # La base de zulu que acme no tiene: get_base desde acme es 404.
        knowledge.create_base(s, z.id, "secreto", "Secreto")
        aid = a.id
        s.commit()

    r = await knowledge.search(sessions, aid, "precios", bases=["info"], max_results=10)
    assert r.ok is True and r.results and [x["content"] for x in r.results] == ["Lista acme"]

    with sessions() as s:
        with pytest.raises(knowledge.NotFound):
            knowledge.get_base(s, aid, "secreto")


async def test_search_requires_bases(sessions, hash_embeddings):
    """`bases` es obligatorio y no vacio: sin bases (None o []) no se busca nada."""
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Precios", content="Lista acme", embed=False)
        cid = c.id
        s.commit()
    with sessions() as s:
        assert knowledge._bases_for_search(s, cid, None) == []
        assert knowledge._bases_for_search(s, cid, []) == []
        assert [x.slug for x in knowledge._bases_for_search(s, cid, ["info"])] == ["info"]
    r = await knowledge.search(sessions, cid, "precios", bases=[], max_results=5)
    assert r.ok is True and r.results == []


async def test_desactivadas_afuera(sessions, hash_embeddings):
    h = hash_embeddings
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        _entrada(s, b, "Horarios", "De 9 a 18", h)
        apagada = _entrada(s, b, "Apagada", "No tiene que aparecer", h, enabled=False)
        cid = c.id
        s.commit()
    # Exact match de la apagada: ni la semántica (matriz) ni la léxica la traen.
    r = await knowledge.search(sessions, cid, "Apagada\nNo tiene que aparecer", bases=["info"], max_results=10)
    assert r.ok is True and all(x["entry_id"] != apagada.id for x in r.results)


# ---------- búsqueda híbrida ----------

async def test_rrf_determinista(sessions, hash_embeddings):
    h = hash_embeddings
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        a = _entrada(s, b, "Precios", "Lista de precios de mayo", h)
        z = _entrada(s, b, "Precios mayoristas", "Descuentos para mayoristas", h)
        cid = c.id
        s.commit()
    # La consulta es exactamente el texto de `a`: semántica la encuentra (coseno 1) y la léxica también
    # (comparte "precios"); `z` entra solo por la léxica.
    q = "Precios\nLista de precios de mayo"
    r1 = await knowledge.search(sessions, cid, q, bases=["info"], max_results=5)
    r2 = await knowledge.search(sessions, cid, q, bases=["info"], max_results=5)
    assert [x["entry_id"] for x in r1.results] == [x["entry_id"] for x in r2.results]
    assert r1.results[0]["entry_id"] == a.id
    assert r1.results[0]["semantic_score"] == pytest.approx(1.0, abs=1e-3)
    assert r1.results[0]["lexical_score"] is not None
    assert r1.results[1]["entry_id"] == z.id
    assert r1.results[1]["semantic_score"] is None
    assert r1.ok is True and r1.reason is None


async def test_sin_modelo_de_embeddings_da_error_sin_lexica(sessions, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_api_key", "")

    async def no_http(*a, **k):
        raise AssertionError("sin modelo de embeddings no se llama al proveedor")

    monkeypatch.setattr(knowledge.embeddings, "_post", no_http)
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Villa del Rosario", content="Sucursal", embed=False)
        cid = c.id
        s.commit()
    r = await knowledge.search(sessions, cid, "villa del rosario", bases=["info"], max_results=5)
    assert r.ok is False and r.reason == "sin modelo de embeddings"
    assert r.results == []  # sin embedding no hay respaldo léxico


async def test_proveedor_falla_da_error_sin_resultados(sessions, hash_embeddings, monkeypatch):
    async def falla(emb, batch, timeout, client):
        raise embeddings.EmbedError("embeddings: HTTP 500", status_code=500)

    monkeypatch.setattr(knowledge.embeddings, "_post", falla)
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Horarios", content="De 9 a 18", embed=False)
        cid = c.id
        s.commit()
    r = await knowledge.search(sessions, cid, "horarios", bases=["info"], max_results=5)
    assert r.ok is False and r.reason == "embedding: error"
    assert r.results == []


async def test_proveedor_lento_da_error_sin_resultados(sessions, hash_embeddings, monkeypatch):
    async def lenta(emb, batch, timeout, client):
        raise TimeoutError

    monkeypatch.setattr(knowledge.embeddings, "_post", lenta)
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Horarios", content="De 9 a 18", embed=False)
        cid = c.id
        s.commit()
    r = await knowledge.search(sessions, cid, "horarios", bases=["info"], max_results=5)
    assert r.ok is False and r.reason == "embedding: timeout"
    assert r.results == []


# ---------- caché de matrices ----------

async def test_cache_invalida_al_subir_revision(sessions, hash_embeddings):
    h = hash_embeddings
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        _entrada(s, b, "Vieja", "Entrada vieja", h)
        cid = c.id
        s.commit()
        before = await knowledge.search(sessions, cid, "Vieja\nEntrada vieja", bases=["info"])
        assert before.ok is True and before.results and before.results[0]["title"] == "Vieja"
        assert before.results[0]["semantic_score"] == pytest.approx(1.0, abs=1e-3)

        # Una entrada nueva sube la revision: la búsqueda la ve sin reiniciar el proceso.
        with sessions() as s:
            b2 = knowledge.get_base(s, cid, "info")
            _entrada(s, b2, "Nueva", "Entrada nueva", h)
            s.commit()
        after = await knowledge.search(sessions, cid, "Nueva\nEntrada nueva", bases=["info"])
        # La nueva entra (la revisión subió y el caché se invalidó); puede compartir "entrada" con la vieja.
        assert after.ok is True and after.results and after.results[0]["title"] == "Nueva"
        assert after.results[0]["semantic_score"] == pytest.approx(1.0, abs=1e-3)


async def test_otra_huella_fuera_de_la_matriz_hasta_el_barrido(sessions, hash_embeddings):
    h = hash_embeddings
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        # Entrada embebida con otra huella: no entra en la matriz semántica (solo léxica).
        _entrada(s, b, "Zona de envíos", "Cobertura nacional", h, model="otro/modelo")
        cid = c.id
        s.commit()
    q = "Zona de envíos\nCobertura nacional"
    r = await knowledge.search(sessions, cid, q, bases=["info"], max_results=5)
    # La léxica la encuentra (sin semantic_score); la semántica la ignora hasta que el barrido la recalcula.
    assert r.ok is True and any(x["title"] == "Zona de envíos" for x in r.results)
    hit = next(x for x in r.results if x["title"] == "Zona de envíos")
    assert hit["semantic_score"] is None

    n, error = await knowledge.embed_pending(sessions)
    assert n == 1 and error is False
    r2 = await knowledge.search(sessions, cid, q, bases=["info"], max_results=5)
    hit2 = next(x for x in r2.results if x["title"] == "Zona de envíos")
    assert hit2["semantic_score"] == pytest.approx(1.0, abs=1e-3)


async def test_dimensiones_mezcladas_en_la_base_no_falla(sessions, hash_embeddings):
    h = hash_embeddings
    otro = HashEmbeddings(dim=8)
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        bien = _entrada(s, b, "Precios", "Lista de precios", h)          # 16 dims
        _entrada(s, b, "Horarios", "De 9 a 18", h)                       # 16 dims
        _entrada(s, b, "Envíos", "A todo el país", otro)                 # 8 dims, misma huella
        cid = c.id
        s.commit()
    # La matriz toma la dimensión más común (16): la entrada de 8 queda afuera sin excepción.
    r = await knowledge.search(sessions, cid, "Precios\nLista de precios", bases=["info"], max_results=10)
    assert r.ok is True
    assert r.results[0]["entry_id"] == bien.id
    assert r.results[0]["semantic_score"] == pytest.approx(1.0, abs=1e-3)
    # Una consulta de otra dimensión saltea la matriz sin excepción (queda la léxica).
    h.dim = 8
    r2 = await knowledge.search(sessions, cid, "Precios", bases=["info"], max_results=10)
    assert r2.ok is True
    assert any(x["title"] == "Precios" for x in r2.results)


# ---------- plan y topes ----------

def test_plan_0_y_topes(sessions, monkeypatch):
    with sessions() as s:
        free = _cliente(s, "free", 0)
        with pytest.raises(Forbidden) as e:
            knowledge.create_base(s, free.id, "info", "Info")
        assert e.value.code == "knowledge_not_in_plan"

        cap = _cliente(s, "cap", 2)
        b = _base(s, cap)
        knowledge.create_entry(s, b, title="A", content="a", embed=False)
        knowledge.create_entry(s, b, title="B", content="b", embed=False)
        s.flush()
        with pytest.raises(QuotaExceeded) as e2:
            knowledge.create_entry(s, b, title="C", content="c", embed=False)
        assert e2.value.code == "knowledge_limit"

        # Tier sin tope (Interno): el techo global de la fase 1 es 2.000.
        inf = _cliente(s, "inf", None)
        b2 = _base(s, inf)
        monkeypatch.setattr(knowledge, "entries_count", lambda ss, cid: 2_000)
        with pytest.raises(QuotaExceeded) as e3:
            knowledge.create_entry(s, b2, title="C", content="c", embed=False)
        assert e3.value.code == "knowledge_limit" and "2000" in e3.value.message


def test_base_en_uso_no_se_borra(sessions):
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        s.add(Agent(client_id=c.id, name="A", slug="a", description="",
                    definition={"knowledge": {"bases": ["info"]}}, version=1))
        s.flush()
        with pytest.raises(Conflict) as e:
            knowledge.delete_base(s, b)
        assert e.value.code == "knowledge_base_in_use"


# ---------- import CSV ----------

def test_parse_csv_con_encabezado_y_delimitadores():
    filas, errores = knowledge.parse_csv(
        "base;pregunta;respuesta\nprecios;¿Cuánto sale?;100\nprecios;Horarios;De 9 a 18\n")
    assert errores == []
    assert [f["title"] for f in filas] == ["¿Cuánto sale?", "Horarios"]
    assert all(f["base"] == "precios" for f in filas)

    filas, errores = knowledge.parse_csv("¿Cuánto sale?,100\nHorarios,De 9 a 18\n")
    assert errores == [] and [f["title"] for f in filas] == ["¿Cuánto sale?", "Horarios"]
    assert all(f["base"] is None for f in filas)


def test_parse_csv_errores_por_fila():
    filas, errores = knowledge.parse_csv("pregunta,respuesta\n,sin titulo\nok,contenido\n")
    assert [e["row"] for e in errores] == [2]
    assert [f["title"] for f in filas] == ["ok"]


def test_parse_csv_linea_en_blanco_y_parrafos():
    """Saltea los registros vacíos después de parsear y numera con la línea del archivo; una respuesta
    entre comillas con una línea en blanco conserva el párrafo."""
    filas, errores = knowledge.parse_csv("pregunta,respuesta\n\n,sin titulo\nOtra,ok\n")
    assert [e["row"] for e in errores] == [3]
    assert [f["title"] for f in filas] == ["Otra"] and filas[0]["row"] == 4
    filas, errores = knowledge.parse_csv(
        'pregunta,respuesta\nPolitica,"Primer párrafo.\n\nSegundo párrafo."\n')
    assert errores == [] and filas[0]["content"] == "Primer párrafo.\n\nSegundo párrafo."
    assert filas[0]["row"] == 4       # el registro termina en la línea 4


def test_decode_csv_utf8_y_cp1252():
    assert knowledge.decode_csv("Teléfono".encode("utf-8-sig")) == "Teléfono"
    assert knowledge.decode_csv("Teléfono".encode("utf-8")) == "Teléfono"
    assert knowledge.decode_csv("Teléfono".encode("cp1252")) == "Teléfono"
    with pytest.raises(Invalid) as e:
        knowledge.decode_csv(b"\x81\x8d")
    assert e.value.code == "invalid_knowledge" and "UTF-8" in e.value.message


def test_import_todo_o_nada(sessions):
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        filas, errores = knowledge.parse_csv("pregunta,respuesta\nUno,1\nDos,2\n")
        assert errores == []
        n = knowledge.import_entries(s, b, filas, embed=False)
        s.commit()
        assert n == 2
        assert knowledge.entries_count(s, c.id) == 2


def test_import_un_solo_flush_y_bump_por_base(sessions, monkeypatch):
    """2.000 filas en dos bases: un `_bump_revision` por base tocada, no uno por fila."""
    with sessions() as s:
        c = _cliente(s, "acme", None)
        b1 = _base(s, c, "uno", "Uno")
        b2 = _base(s, c, "dos", "Dos")
        bumps = []
        real = knowledge._bump_revision
        monkeypatch.setattr(knowledge, "_bump_revision",
                            lambda base: (bumps.append(base.slug), real(base))[1])
        filas = [{"row": i + 2, "base": "uno" if i % 2 else "dos", "title": f"Preg {i}", "content": "x"}
                 for i in range(2_000)]
        n = knowledge.import_entries(s, b1, filas, bases={"uno": b1, "dos": b2}, embed=False)
        s.commit()
        assert n == 2_000 and knowledge.entries_count(s, c.id) == 2_000
        assert bumps.count("uno") == 1 and bumps.count("dos") == 1


# ---------- embeddings pendientes ----------

async def test_embed_pending_completa_los_null(sessions, hash_embeddings):
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Horarios", content="De 9 a 18", embed=False)
        cid = c.id
        s.commit()
    n, error = await knowledge.embed_pending(sessions)
    assert n == 1 and error is False
    with sessions() as s:
        row = s.scalar(select(KnowledgeEntry).limit(1))
        assert row.embedding is not None
        assert row.embedding_model == _fingerprint(cid)


async def test_embed_pending_no_pisa_una_entrada_editada_mientras_embebe(sessions, hash_embeddings,
                                                                          monkeypatch):
    """Si la entrada cambia mientras el proveedor responde, el vector viejo no se guarda: el barrido
    siguiente toma el texto nuevo."""
    h = hash_embeddings
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        e = knowledge.create_entry(s, b, title="Vieja", content="Texto viejo", embed=False)
        eid = e.id
        cid = c.id
        s.commit()
    real_post = knowledge.embeddings._post

    async def post_editando(emb, batch, timeout, client):
        with sessions() as s2:          # mientras el proveedor "responde", otra sesión edita la entrada
            row = s2.get(KnowledgeEntry, eid)
            row.title = "Nueva"
            row.content = "Texto nuevo"
            row.updated_at = utcnow() + datetime.timedelta(seconds=1)
            s2.commit()
        return h.payload(batch)

    monkeypatch.setattr(knowledge.embeddings, "_post", post_editando)
    assert await knowledge.embed_pending(sessions) == (0, False)
    with sessions() as s:
        row = s.get(KnowledgeEntry, eid)
        assert row.embedding is None and row.embedding_model is None
    monkeypatch.setattr(knowledge.embeddings, "_post", real_post)
    assert await knowledge.embed_pending(sessions) == (1, False)
    with sessions() as s:
        row = s.get(KnowledgeEntry, eid)
        assert row.embedding == h.vectors([knowledge._entry_text(row)])[0].tobytes()
        assert row.embedding_model == _fingerprint(cid)


# ---------- embedder del catálogo (E2) ----------

def test_embedder_key_propia_y_huella_igual_entre_clientes(sessions, hash_embeddings, monkeypatch):
    with sessions() as s:
        a = _cliente(s, "acme", 100)
        b = _cliente(s, "zulu", 100)
        _base(s, a)
        _base(s, b)
        aid, bid = a.id, b.id
        s.commit()
    _catalogo_embedding(sessions, monkeypatch, server_key="sk-global-1", model="qwen/emb",
                        own={aid: "sk-acme-1"})
    with sessions() as s:
        _entrada(s, knowledge.get_base(s, aid, "info"), "Horarios", "De 9 a 18", hash_embeddings)
        _entrada(s, knowledge.get_base(s, bid, "info"), "Horarios", "De 9 a 18", hash_embeddings)
        s.commit()
    emb_a, emb_b = embeddings.resolve(aid), embeddings.resolve(bid)
    assert isinstance(emb_a, embeddings.Embedder) and isinstance(emb_b, embeddings.Embedder)
    assert emb_a.key == "sk-acme-1" and emb_a.source == "cliente"
    assert emb_b.key == "sk-global-1" and emb_b.source == "atentina"
    assert emb_a.fingerprint == emb_b.fingerprint == f"atentina:{DEFAULT_EMBEDDING_SLUG}:qwen/emb"
    hash_embeddings.calls.clear()
    q = "Horarios\nDe 9 a 18"
    r = asyncio.run(knowledge.search(sessions, aid, q, bases=["info"]))
    assert r.ok is True and hash_embeddings.calls[-1][2] == "sk-acme-1"
    assert r.results[0]["semantic_score"] == pytest.approx(1.0, abs=1e-3)
    r = asyncio.run(knowledge.search(sessions, bid, q, bases=["info"]))
    assert r.ok is True and hash_embeddings.calls[-1][2] == "sk-global-1"
    assert {c[2] for c in hash_embeddings.calls} == {"sk-acme-1", "sk-global-1"}


def test_embedder_key_ilegible_da_error_y_no_cae_a_la_global(sessions, hash_embeddings, monkeypatch):
    with sessions() as s:
        a = _cliente(s, "acme", 100)
        b = _base(s, a)
        knowledge.create_entry(s, b, title="Horarios", content="De 9 a 18", embed=False)
        aid = a.id
        s.commit()
    _catalogo_embedding(sessions, monkeypatch, server_key="sk-global-1", model="qwen/emb",
                        own={aid: "sk-acme-1"}, own_under_key=Fernet.generate_key().decode())
    emb = embeddings.resolve(aid)
    assert isinstance(emb, embeddings.Unavailable)
    assert emb.reason == "key ilegible (WA_TOKEN_KEY)" and emb.source == "cliente"
    hash_embeddings.calls.clear()
    r = asyncio.run(knowledge.search(sessions, aid, "horarios", bases=["info"]))
    assert r.ok is False and r.reason == "key ilegible (WA_TOKEN_KEY)" and r.results == []
    assert hash_embeddings.calls == []  # no usa la key global


def test_embedder_timeout_circuito_abierto_y_key_propia_sigue(sessions, hash_embeddings, monkeypatch):
    import httpx

    with sessions() as s:
        a = _cliente(s, "acme", 100)
        b = _cliente(s, "zulu", 100)
        ba, bb = _base(s, a), _base(s, b)
        knowledge.create_entry(s, ba, title="Horarios", content="De 9 a 18", embed=False)
        knowledge.create_entry(s, bb, title="Horarios", content="De 9 a 18", embed=False)
        aid, bid = a.id, b.id
        s.commit()
    _catalogo_embedding(sessions, monkeypatch, server_key="sk-global-1", model="qwen/emb",
                        own={bid: "sk-zulu-1"})
    working_post = knowledge.embeddings._post
    intentos = []

    async def lenta(emb, batch, timeout, client):
        intentos.append(emb.key)
        raise httpx.ReadTimeout("boom")

    monkeypatch.setattr(knowledge.embeddings, "_post", lenta)
    from app.llm.resolver import BREAKER_FAILS
    for _ in range(BREAKER_FAILS):
        r = asyncio.run(knowledge.search(sessions, aid, "horarios", bases=["info"]))
        assert r.ok is False and r.reason == "embedding: timeout" and r.results == []
    assert intentos == ["sk-global-1"] * BREAKER_FAILS
    assert isinstance(embeddings.resolve(aid, query=True), embeddings.Unavailable)
    r = asyncio.run(knowledge.search(sessions, aid, "horarios", bases=["info"]))
    assert r.ok is False and r.reason == "circuito abierto" and r.results == []
    assert len(intentos) == BREAKER_FAILS  # no hubo otro POST
    # El cliente con key propia tiene otro circuito y sigue andando.
    monkeypatch.setattr(knowledge.embeddings, "_post", working_post)
    r = asyncio.run(knowledge.search(sessions, bid, "horarios", bases=["info"]))
    assert r.ok is True and any(x["title"] == "Horarios" for x in r.results)


def test_embedder_prefijo_solo_en_la_consulta(sessions, hash_embeddings, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_query_prefix", "Instruct: x\nQuery: ")
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Horarios", content="De 9 a 18")
        cid = c.id
        s.commit()
    # Guardar (embeder la entrada) no lleva el prefijo.
    textos_guardado = [c[0][0] for c in hash_embeddings.calls]
    assert textos_guardado == ["Horarios\nDe 9 a 18"]
    hash_embeddings.calls.clear()
    r = asyncio.run(knowledge.search(sessions, cid, "horarios", bases=["info"]))
    assert r.ok is True
    assert hash_embeddings.calls[-1][0] == ["Instruct: x\nQuery: horarios"]


def test_repr_del_embedder_no_muestra_la_key():
    emb = embeddings.Embedder(url="http://emb.test/v1", key="sk-secreto-1234", model="m")
    assert "sk-secreto-1234" not in repr(emb) and "sk-secreto-1234" not in str(emb)
    assert emb.fingerprint == f"atentina:{DEFAULT_EMBEDDING_SLUG}:m"


async def test_pool_no_comparte_cliente_entre_keys():
    from app.llm.embeddings import Embedder, _query_client
    a = Embedder(url="http://emb.test/v1", key="k1", model="m")
    b = Embedder(url="http://emb.test/v1", key="k2", model="m")
    a2 = Embedder(url="http://emb.test/v1", key="k1", model="m")
    ca, cb, ca2 = await asyncio.gather(_query_client(a), _query_client(b), _query_client(a2))
    try:
        assert ca is ca2 and ca is not cb
    finally:
        await ca.aclose()
        await cb.aclose()


async def test_minutos_upsert_por_origen_y_resultado(sessions):
    knowledge._record_search_minute(sessions, "atentina", True)
    knowledge._record_search_minute(sessions, "atentina", False)
    knowledge._record_search_minute(sessions, "atentina", True)
    knowledge._record_search_minute(sessions, "cliente", False)
    with sessions() as s:
        rows = {(r.source): (r.ok, r.failed) for r in s.scalars(select(KnowledgeSearchMinute))}
    assert rows == {"atentina": (2, 1), "cliente": (0, 1)}


async def test_minutos_se_registra_en_la_busqueda(sessions, hash_embeddings):
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Horarios", content="De 9 a 18", embed=False)
        cid = c.id
        s.commit()
    await knowledge.search(sessions, cid, "horarios", bases=["info"])
    tareas = list(knowledge._minute_tasks)
    assert tareas
    await asyncio.gather(*tareas)
    with sessions() as s:
        row = s.scalar(select(KnowledgeSearchMinute))
        assert row is not None and (row.source, row.ok, row.failed) == ("atentina", 1, 0)


# ---------- barredor: rondas, keys, ritmo, kick y errores (E3) ----------

async def test_barrido_por_cliente_key_propia_huecos_primero_y_ritmo(sessions, hash_embeddings, monkeypatch):
    with sessions() as s:
        a = _cliente(s, "acme", 100)
        b = _cliente(s, "zulu", 100)
        ba, bb = _base(s, a), _base(s, b)
        knowledge.create_entry(s, ba, title="Entrada A", content="Texto A", embed=False)
        knowledge.create_entry(s, bb, title="Entrada B", content="Texto B", embed=False)
        s.add(KnowledgeGap(client_id=a.id, question="Pregunta A", question_norm="pregunta a",
                           occurrences=1, last_seen_at=utcnow(), status="pending"))
        s.add(KnowledgeGap(client_id=b.id, question="Pregunta B", question_norm="pregunta b",
                           occurrences=1, last_seen_at=utcnow(), status="pending"))
        aid, bid = a.id, b.id
        s.commit()
    _catalogo_embedding(sessions, monkeypatch, server_key="sk-global-1", model="qwen/emb",
                        own={aid: "sk-acme-1"})
    monkeypatch.setattr(settings, "knowledge_embed_pace_seconds", 0.5)
    esperas: list[float] = []

    async def reloj(segundos: float) -> None:
        esperas.append(segundos)

    hash_embeddings.calls.clear()
    n, error = await knowledge.embed_pending(sessions, limit=1, pace=reloj)
    assert (n, error) == (2, False)
    assert esperas == [0.5]  # reloj inyectado: una espera entre los dos clientes
    textos = {c[2]: c[0] for c in hash_embeddings.calls}
    assert textos == {"sk-acme-1": ["Pregunta A"], "sk-global-1": ["Pregunta B"]}
    with sessions() as s:
        assert all(g.embedding is not None for g in s.scalars(select(KnowledgeGap)))
        assert all(e.embedding is None for e in s.scalars(select(KnowledgeEntry)))
    # Segunda tanda: recién ahora las entradas, cada una con la key de su cliente.
    hash_embeddings.calls.clear()
    n, error = await knowledge.embed_pending(sessions, limit=1, pace=reloj)
    assert (n, error) == (2, False)
    textos = {c[2]: c[0] for c in hash_embeddings.calls}
    assert textos == {"sk-acme-1": ["Entrada A\nTexto A"], "sk-global-1": ["Entrada B\nTexto B"]}


async def test_barrido_key_ilegible_es_error_sin_frenar_al_otro(sessions, hash_embeddings, monkeypatch,
                                                                 caplog):
    with sessions() as s:
        a = _cliente(s, "acme", 100)
        b = _cliente(s, "zulu", 100)
        knowledge.create_entry(s, _base(s, a), title="Entrada A", content="Texto A", embed=False)
        knowledge.create_entry(s, _base(s, b), title="Entrada B", content="Texto B", embed=False)
        aid, bid = a.id, b.id
        s.commit()
    _catalogo_embedding(sessions, monkeypatch, server_key="sk-global-1", model="qwen/emb",
                        own={aid: "sk-acme-1"}, own_under_key=Fernet.generate_key().decode())
    hash_embeddings.calls.clear()
    with caplog.at_level(logging.WARNING):
        n, error = await knowledge.embed_pending(sessions)
    assert (n, error) == (1, True)
    assert [c[2] for c in hash_embeddings.calls] == ["sk-global-1"]
    with sessions() as s:
        rows = {r.client_id: r for r in s.scalars(select(KnowledgeEntry))}
        assert rows[aid].embedding is None and rows[bid].embedding is not None
    assert aid in caplog.text and "key ilegible" in caplog.text
    assert "sk-global-1" not in caplog.text and "sk-acme-1" not in caplog.text


async def test_barrido_sin_modelo_es_error_solo_si_hay_pendientes(sessions, monkeypatch):
    monkeypatch.setattr(settings, "embeddings_api_key", "")
    with sessions() as s:
        c = _cliente(s, "acme", 100)
        knowledge.create_entry(s, _base(s, c), title="A", content="B", embed=False)
        s.commit()
    assert await knowledge.embed_pending(sessions) == (0, True)
    with sessions() as s:
        s.delete(s.scalar(select(KnowledgeEntry)))
        s.commit()
    assert await knowledge.embed_pending(sessions) == (0, False)


async def test_cambiar_default_kick_recalcula_en_varias_rondas_huecos_primero(sessions, hash_embeddings,
                                                                                monkeypatch):
    from app import db as app_db
    monkeypatch.setattr(app_db, "get_sessionmaker", lambda: sessions)
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    with sessions() as s:
        server = InferenceServer(name="OpenRouter", kind="openrouter", base_url="https://openrouter.ai/api/v1",
                                 api_key_enc=crypto.encrypt("sk-global-1"), last4="1", enabled=True)
        s.add(server)
        s.flush()
        m1 = InferenceModel(slug="emb1", label="Emb 1", description="", server_id=server.id, model="vendor/m1",
                            task="embedding", query_prefix="", is_default=True, enabled=True)
        m2 = InferenceModel(slug="emb2", label="Emb 2", description="", server_id=server.id, model="vendor/m2",
                            task="embedding", query_prefix="", is_default=False, enabled=True)
        s.add_all([m1, m2])
        s.flush()
        c = _cliente(s, "acme", 100)
        b = _base(s, c)
        knowledge.create_entry(s, b, title="Entrada", content="Texto", embed=False)
        knowledge.create_entry(s, b, title="Otra", content="Texto 2", embed=False)
        s.add(KnowledgeGap(client_id=c.id, question="¿Pregunta?", question_norm="pregunta",
                           occurrences=1, last_seen_at=utcnow(), status="pending"))
        m1id, m2id = m1.id, m2.id
        s.commit()
    catalog = DbCatalog(sessions, start=False)
    assert catalog.refresh() is True
    set_catalog(catalog)
    assert await knowledge.embed_pending(sessions) == (3, False)
    assert knowledge.has_pending(sessions) is False
    # Varias rondas con EMBED_BATCH 1 y sin espera real; se espía la espera de tick para saber cuándo está idle.
    monkeypatch.setattr(knowledge, "EMBED_BATCH", 1)

    async def sin_espera(_segundos: float) -> None:
        return None

    monkeypatch.setattr(knowledge, "_sleep", sin_espera)
    idle = asyncio.Event()
    real_wait = knowledge._wait_kick

    async def wait_spy(event, timeout):
        if timeout >= 100:
            idle.set()
        return await real_wait(event, timeout)

    monkeypatch.setattr(knowledge, "_wait_kick", wait_spy)
    task = asyncio.create_task(knowledge.knowledge_embed_loop(interval=300))
    try:
        await asyncio.wait_for(idle.wait(), 2)
        with sessions() as s:
            s.get(InferenceModel, m1id).is_default = False
            s.get(InferenceModel, m2id).is_default = True
            s.commit()
        catalog.refresh()
        hash_embeddings.calls.clear()
        knowledge.kick()

        async def hasta_vaciar() -> None:
            while await asyncio.to_thread(knowledge.has_pending, sessions):
                await asyncio.sleep(0.005)

        await asyncio.wait_for(hasta_vaciar(), 2)
        fingerprint = "atentina:emb2:vendor/m2"
        with sessions() as s:
            assert {e.embedding_model for e in s.scalars(select(KnowledgeEntry))} == {fingerprint}
            assert {g.embedding_model for g in s.scalars(select(KnowledgeGap))} == {fingerprint}
        # Huecos primero: la primera llamada del recálculo es la pregunta.
        assert hash_embeddings.calls[0][0] == ["¿Pregunta?"]
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_barrido_error_espera_30_y_tres_seguidos_al_tick(sessions, monkeypatch):
    from app import db as app_db
    monkeypatch.setattr(app_db, "get_sessionmaker", lambda: sessions)
    monkeypatch.setattr(knowledge, "_cleanup_search_minutes", lambda *a, **k: 0)

    async def falla(*a, **k):
        return 0, True

    monkeypatch.setattr(knowledge, "embed_pending", falla)
    esperas: list[float] = []

    async def wait_spy(event, timeout):
        esperas.append(timeout)
        if len(esperas) >= 3:
            raise asyncio.CancelledError
        return None

    monkeypatch.setattr(knowledge, "_wait_kick", wait_spy)
    with pytest.raises(asyncio.CancelledError):
        await knowledge.knowledge_embed_loop(interval=300)
    assert esperas == [30.0, 30.0, 300]


def test_limpieza_de_minutos_mayores_a_un_dia(sessions):
    now = utcnow()
    with sessions() as s:
        s.add(KnowledgeSearchMinute(minute=now - datetime.timedelta(days=2), source="atentina", ok=1, failed=0))
        s.add(KnowledgeSearchMinute(minute=now - datetime.timedelta(hours=2), source="cliente", ok=0, failed=2))
        s.commit()
    assert knowledge._cleanup_search_minutes(sessions, now=now) == 1
    with sessions() as s:
        rows = list(s.scalars(select(KnowledgeSearchMinute)))
        assert len(rows) == 1 and rows[0].source == "cliente"


# ---------- léxica de Postgres (solo con TEST_DB_DSN) ----------

@pytest.mark.skipif(not os.getenv("TEST_DB_DSN"), reason="TEST_DB_DSN (Postgres) no definido")
def test_lexica_postgres_sin_tildes():
    import sqlalchemy as sa
    from alembic import command
    from app.db import make_sessions
    from .test_migration_0005 import _run

    engine = sa.create_engine(os.environ["TEST_DB_DSN"])
    with engine.begin() as conn:
        conn.execute(sa.text("DROP SCHEMA public CASCADE"))
        conn.execute(sa.text("CREATE SCHEMA public"))
    _run(engine, command.upgrade, "head")

    with engine.begin() as conn:
        conn.execute(sa.text(
            "INSERT INTO tiers (id, name, description, created_at, updated_at) "
            "VALUES ('t1', 'T', '', now(), now())"))
        conn.execute(sa.text(
            "INSERT INTO clients (id, name, slug, tier_id, active, created_at, updated_at) "
            "VALUES ('c1', 'C', 'c', 't1', true, now(), now())"))
        conn.execute(sa.text(
            "INSERT INTO knowledge_bases (id, client_id, slug, name, description, revision, created_at, updated_at) "
            "VALUES ('b1', 'c1', 'info', 'Info', '', 1, now(), now())"))
        conn.execute(sa.text(
            "INSERT INTO knowledge_entries (id, base_id, client_id, title, content, enabled, source, media_text, "
            "created_at, updated_at) VALUES ('e1', 'b1', 'c1', 'Sucursal Villa del Rosario', "
            "'Estamos en Villa del Rosario', true, 'manual', '', now(), now())"))

    import asyncio
    sessions = make_sessions(engine)
    out = asyncio.run(knowledge.search(sessions, "c1", "villa del rosario", bases=["info"], max_results=5))
    assert [r["title"] for r in out.results] == ["Sucursal Villa del Rosario"]
    engine.dispose()
