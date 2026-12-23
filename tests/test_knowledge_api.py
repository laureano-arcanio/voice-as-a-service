"""Base de conocimiento: API y catálogo del MCP (T4). Permisos del Diseño 7 (Admin y Usuario editan
entradas, bases solo Admin, soporte escribe, aislamiento entre clientes), plan y topes, import con
errores por fila y la prueba de búsqueda (con `hash_embeddings`; sin default de embeddings da error)."""
import pytest

from .test_api import V1, admin, client_user, make_client, make_tier  # noqa: F401  (admin: fixture)


def _cliente(admin, slug="acme", max_entries=100, **extra):
    return make_client(admin, slug=slug, max_knowledge_entries=max_entries, **extra)


def _crear_base(http, cid, slug="info", name="Info", description=""):
    r = http.post(f"{V1}/clients/{cid}/knowledge-bases",
                  json={"slug": slug, "name": name, "description": description})
    assert r.status_code == 201, r.text
    return r.json()


def _crear_entrada(http, cid, base="info", title="Horarios", content="De 9 a 18"):
    r = http.post(f"{V1}/clients/{cid}/knowledge-bases/{base}/entries",
                  json={"title": title, "content": content})
    assert r.status_code == 201, r.text
    return r.json()


# ---------- CRUD ----------

def test_bases_y_entradas_crud(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    b = _crear_base(admin, cid, description="Horarios y precios")
    assert b["slug"] == "info" and b["revision"] == 1 and b["used_by"] == []
    assert [x["slug"] for x in admin.get(f"{V1}/clients/{cid}/knowledge-bases").json()] == ["info"]

    e = _crear_entrada(admin, cid)
    assert e["base"] == "info" and e["enabled"] is True and e["embedded"] is True
    assert e["source"] == "manual"

    page = admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()
    assert page["total"] == 1 and page["items"][0]["title"] == "Horarios"
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                     params={"q": "horarios"}).json()["total"] == 1
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                     params={"q": "nada"}).json()["total"] == 0

    e = admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}",
                    json={"content": "De 8 a 20"}).json()
    assert e["content"] == "De 8 a 20"
    e = admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}",
                    json={"enabled": False}).json()
    assert e["enabled"] is False
    assert admin.delete(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}").status_code == 204
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["total"] == 0

    # PATCH de la base y borrado.
    b = admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info",
                    json={"description": "Solo descripción"}).json()
    assert b["name"] == "Info" and b["description"] == "Solo descripción"
    b = admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info",
                    json={"name": "Información", "description": "Nuevo"}).json()
    assert b["name"] == "Información" and b["description"] == "Nuevo"
    assert admin.delete(f"{V1}/clients/{cid}/knowledge-bases/info").status_code == 204
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases").json() == []


# ---------- permisos (Diseño 7) ----------

def test_admin_y_usuario_editan_entradas(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    admin_user = client_user(api, admin, c)
    user = client_user(api, admin, c, email="operador@acme.com", client_role="user")
    _crear_base(admin_user, cid)
    e = _crear_entrada(admin_user, cid)
    # El Usuario lee y edita entradas (y crea y borra las suyas).
    assert user.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["total"] == 1
    e = user.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}",
                   json={"content": "De 10 a 19"}).json()
    assert e["content"] == "De 10 a 19"
    assert user.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                     json={"title": "Dirección", "content": "Av. Siempre Viva"}).status_code == 201
    assert user.delete(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e['id']}").status_code == 204


def test_usuario_no_crea_ni_borra_bases(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    admin_user = client_user(api, admin, c)
    user = client_user(api, admin, c, email="operador@acme.com", client_role="user")
    _crear_base(admin_user, cid)
    # Las bases son solo de Admin del cliente: crear, editar y borrar dan 403.
    r = user.post(f"{V1}/clients/{cid}/knowledge-bases", json={"slug": "otra", "name": "Otra"})
    assert (r.status_code, r.json()["code"]) == (403, "client_admin_required")
    r = user.patch(f"{V1}/clients/{cid}/knowledge-bases/info", json={"name": "X"})
    assert (r.status_code, r.json()["code"]) == (403, "client_admin_required")
    r = user.delete(f"{V1}/clients/{cid}/knowledge-bases/info")
    assert (r.status_code, r.json()["code"]) == (403, "client_admin_required")
    # Leer, sí.
    assert user.get(f"{V1}/clients/{cid}/knowledge-bases").json()[0]["slug"] == "info"


def test_soporte_lee_y_escribe(api, admin):
    """D2: un admin entrando como el cliente edita bases y entradas (como agentes y herramientas)."""
    c = _cliente(admin)
    cid = c["id"]
    support = {"X-Atentina-Client": cid}
    _crear_base(admin, cid, description="del soporte")
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases", headers=support).json()[0]["slug"] == "info"
    e = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries",
                   json={"title": "Horarios", "content": "De 9 a 18"}, headers=support)
    assert e.status_code == 201
    assert admin.patch(f"{V1}/clients/{cid}/knowledge-bases/info/entries/{e.json()['id']}",
                       json={"content": "De 8 a 20"}, headers=support).status_code == 200


def test_otro_cliente_404(api, admin):
    acme = _cliente(admin, slug="acme")
    other = _cliente(admin, slug="otra")
    _crear_base(admin, acme["id"])
    e = _crear_entrada(admin, acme["id"])
    user = client_user(api, admin, other, email="otra@otra.com")
    # Base, entrada y búsqueda del otro cliente: 404 (no se revela que existe).
    assert user.get(f"{V1}/clients/{acme['id']}/knowledge-bases").status_code == 404
    assert user.get(f"{V1}/clients/{acme['id']}/knowledge-bases/info/entries").status_code == 404
    assert user.patch(f"{V1}/clients/{acme['id']}/knowledge-bases/info/entries/{e['id']}",
                      json={"content": "x"}).status_code == 404
    assert user.delete(f"{V1}/clients/{acme['id']}/knowledge-bases/info").status_code == 404


# ---------- plan y topes ----------

def test_plan_0_y_tope(api, admin):
    free = make_client(admin, slug="free", tier=make_tier(admin, name="Free"))
    # Plan sin la función (max_knowledge_entries == 0): 403 knowledge_not_in_plan.
    user = client_user(api, admin, free, email="free@free.com")
    r = user.post(f"{V1}/clients/{free['id']}/knowledge-bases", json={"slug": "info", "name": "Info"})
    assert (r.status_code, r.json()["code"]) == (403, "knowledge_not_in_plan")

    cap = _cliente(admin, slug="cap", max_entries=2)
    cap_user = client_user(api, admin, cap, email="cap@cap.com")
    _crear_base(cap_user, cap["id"])
    _crear_entrada(cap_user, cap["id"], title="Uno", content="1")
    _crear_entrada(cap_user, cap["id"], title="Dos", content="2")
    r = cap_user.post(f"{V1}/clients/{cap['id']}/knowledge-bases/info/entries",
                      json={"title": "Tres", "content": "3"})
    assert (r.status_code, r.json()["code"]) == (429, "knowledge_limit")


def test_base_en_uso_409(api, admin):
    from app.models import Agent

    c = _cliente(admin)
    cid = c["id"]
    _crear_base(admin, cid)
    with api.sessions() as s:
        s.add(Agent(client_id=cid, name="A", slug="a", description="",
                    definition={"knowledge": {"bases": ["info"]}}, version=1))
        s.commit()
    r = admin.delete(f"{V1}/clients/{cid}/knowledge-bases/info")
    assert (r.status_code, r.json()["code"]) == (409, "knowledge_base_in_use")


# ---------- import CSV ----------

def test_import_con_errores_por_fila(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    _crear_base(admin, cid)
    csv_texto = "pregunta,respuesta\nHorarios,De 9 a 18\n,sin titulo\nPrecios,Desde 100\n"
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/import", json={"csv": csv_texto})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2
    assert body["errors"] == [{"row": 3, "message": "La pregunta (título) no puede estar vacía"}]
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["total"] == 2

    # El mismo CSV por multipart (como el panel).
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/import",
                   files={"file": ("entradas.csv", csv_texto.encode(), "text/csv")})
    assert r.status_code == 200 and r.json()["created"] == 2


def test_import_usa_la_columna_base(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    _crear_base(admin, cid, slug="info", name="Info")
    _crear_base(admin, cid, slug="precios", name="Precios")
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/import",
                   json={"csv": "base,pregunta,respuesta\nprecios,¿Cuánto sale?,100\n"
                                "no_existe,Otro,200\ninfo,Envíos,En 24 h\n"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["created"] == 2
    assert body["errors"] == [{"row": 3, "message": "Base inexistente: no_existe"}]
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/precios/entries").json()["total"] == 1
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["total"] == 1


def test_import_cp1252_y_bytes_invalidos(api, admin):
    """El archivo puede venir en cp1252 (Excel en español): las tildes llegan bien. Bytes que no son texto
    (ni UTF-8 ni cp1252) dan 422."""
    c = _cliente(admin)
    cid = c["id"]
    _crear_base(admin, cid)
    url = f"{V1}/clients/{cid}/knowledge-bases/info/entries/import"
    cp1252 = "pregunta,respuesta\nTeléfono,11 5555 0000\n".encode("cp1252")
    r = admin.post(url, files={"file": ("datos.csv", cp1252, "text/csv")})
    assert r.status_code == 200, r.text
    assert r.json() == {"created": 1, "errors": []}
    page = admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()
    assert page["items"][0]["title"] == "Teléfono"
    # 0x81 no existe en cp1252 y no es UTF-8 válido.
    r = admin.post(url, files={"file": ("malo.csv", b"\x81\x8d\x8f", "text/csv")})
    assert r.status_code == 422 and r.json()["code"] == "invalid_knowledge"
    assert "UTF-8" in r.json()["detail"]


def test_import_cuerpo_invalido_da_422(api, admin):
    c = _cliente(admin)
    cid = c["id"]
    _crear_base(admin, cid)
    url = f"{V1}/clients/{cid}/knowledge-bases/info/entries/import"
    r = admin.post(url, content=b"{no es json", headers={"content-type": "application/json"})
    assert r.status_code == 422 and r.json()["code"] == "invalid_knowledge"
    for body in ({"csv": ""}, {}):
        r = admin.post(url, json=body)
        assert r.status_code == 422 and r.json()["code"] == "invalid_knowledge"


def test_import_linea_en_blanco_y_parrafos(api, admin):
    """El número de fila es la línea del archivo; una respuesta entre comillas con línea en blanco se conserva."""
    c = _cliente(admin)
    cid = c["id"]
    _crear_base(admin, cid)
    csv_texto = 'pregunta,respuesta\n\n,sin titulo\nPolitica,"Primer párrafo.\n\nSegundo párrafo."\n'
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/import", json={"csv": csv_texto})
    assert r.status_code == 200, r.text
    assert r.json()["created"] == 1
    assert r.json()["errors"] == [{"row": 3, "message": "La pregunta (título) no puede estar vacía"}]
    entry = admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["items"][0]
    assert entry["content"] == "Primer párrafo.\n\nSegundo párrafo."


def test_import_todo_o_nada_contra_el_tope(api, admin):
    c = _cliente(admin, max_entries=1)
    cid = c["id"]
    _crear_base(admin, cid)
    r = admin.post(f"{V1}/clients/{cid}/knowledge-bases/info/entries/import",
                   json={"csv": "pregunta,respuesta\nUno,1\nDos,2\n"})
    assert (r.status_code, r.json()["code"]) == (429, "knowledge_limit")
    assert admin.get(f"{V1}/clients/{cid}/knowledge-bases/info/entries").json()["total"] == 0


# ---------- prueba de búsqueda ----------

def test_busqueda_de_prueba_aislada(api, admin, hash_embeddings):  # noqa: F811
    acme = _cliente(admin, slug="acme")
    other = _cliente(admin, slug="otra")
    _crear_base(admin, acme["id"])
    _crear_base(admin, other["id"])
    _crear_entrada(admin, acme["id"], title="Villa del Rosario", content="Sucursal norte")
    _crear_entrada(admin, other["id"], title="Villa del Rosario", content="Sucursal sur")

    out = admin.post(f"{V1}/clients/{acme['id']}/knowledge/search",
                     json={"query": "Villa del Rosario\nSucursal norte"}).json()
    assert out["ok"] is True and out["reason"] is None
    assert len(out["results"]) == 1
    assert out["results"][0]["content"] == "Sucursal norte"
    assert out["results"][0]["semantic_score"] == pytest.approx(1.0, abs=1e-3)
    assert out["results"][0]["score"] > 0

    # `bases` limita a las pedidas; una base inexistente devuelve vacío.
    out = admin.post(f"{V1}/clients/{acme['id']}/knowledge/search",
                     json={"query": "villa", "bases": ["no_existe"]}).json()
    assert out["ok"] is True and out["results"] == []


def test_busqueda_de_prueba_sin_embeddings_da_error(api, admin, monkeypatch):  # noqa: F811
    from app.config import settings
    c = _cliente(admin, slug="sinemb")
    _crear_base(admin, c["id"])
    _crear_entrada(admin, c["id"], title="Villa del Rosario", content="Sucursal norte")
    monkeypatch.setattr(settings, "embeddings_api_key", "")
    out = admin.post(f"{V1}/clients/{c['id']}/knowledge/search",
                     json={"query": "villa del rosario"}).json()
    assert out == {"results": [], "ok": False, "reason": "sin modelo de embeddings"}


# ---------- catálogo del MCP ----------

def test_mcp_catalogo_de_conocimiento():
    from app.mcp import catalog

    assert "knowledge" in catalog.DEFAULT and "knowledge" not in catalog.CORE
    tools = {t.name: t for t in catalog.TOOLS if t.toolset == "knowledge"}
    assert set(tools) == {"list_knowledge_bases", "create_knowledge_base", "update_knowledge_base",
                          "delete_knowledge_base", "list_knowledge_entries", "create_knowledge_entry",
                          "update_knowledge_entry", "delete_knowledge_entry", "import_knowledge_entries",
                          "search_knowledge", "list_knowledge_gaps", "answer_knowledge_gap",
                          "merge_knowledge_gap", "dismiss_knowledge_gap", "list_knowledge_media",
                          "upload_knowledge_media", "update_knowledge_media", "delete_knowledge_media"}
    assert all(t.features == ("knowledge",) for t in tools.values())
    # Bases: solo Admin del cliente; borrar es destructivo; la búsqueda es una prueba (lectura).
    assert {n for n, t in tools.items() if t.admin_only} == {
        "create_knowledge_base", "update_knowledge_base", "delete_knowledge_base"}
    assert {n for n, t in tools.items() if t.destructive} == {
        "delete_knowledge_base", "delete_knowledge_entry", "delete_knowledge_media"}
    assert tools["search_knowledge"].reads is True
