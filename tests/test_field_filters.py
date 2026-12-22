"""Filtro de las listas por los datos del análisis (docs/features/FILTRO_ANALISIS.md), por GET /calls: la semántica de
cada operador por tipo, el catálogo por versiones, los 422 y el aislamiento entre clientes."""
import datetime
import uuid

import pytest

from app.agents.templates import reference_data
from app.models import ConversationRow

from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401  (admin: fixture)

AT = datetime.datetime(2026, 10, 5, 12, 0)


def F(name, type_="string", **kw):
    return {"name": name, "description": name, "type": type_, **kw}


V1_FIELDS = [F("nombre"), F("cantidad", "integer"), F("quiere", "boolean"), F("tipo", "choice", options=["a", "b"]),
             F("tel", "phone"), F("mail", "email"), F("nota")]
# La versión vigente: sin `nota`, una opción más y `cantidad` ahora es texto no (sigue integer).
V2_FIELDS = [F("nombre"), F("cantidad", "integer"), F("quiere", "boolean"),
             F("tipo", "choice", options=["b", "c"]), F("tel", "phone"), F("mail", "email")]


def _definition(fields):
    d = reference_data("sales_discovery")
    d["analysis"] = {**d["analysis"], "fields": fields}
    return d


@pytest.fixture
def world(api, admin):
    acme, beta = make_client(admin, "acme"), make_client(admin, "beta")
    agent = make_agent(admin, acme)
    other_agent = make_agent(admin, beta)
    assert admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": _definition(V1_FIELDS)}).status_code == 200
    assert admin.put(f"{V1}/agents/{agent['id']}/definition", json={"definition": _definition(V2_FIELDS)}).status_code == 200
    user = client_user(api, admin, acme)
    rows = {
        "ana": {"nombre": "Ana López", "cantidad": 10, "quiere": True, "tipo": "a", "tel": "3511234567",
                "mail": "ana@x.com", "nota": None},
        "beto": {"nombre": "100% beto_x", "cantidad": 3, "quiere": False, "tipo": "C", "tel": "3519999999",
                 "mail": None, "nota": "vip"},
        # Valores guardados con otro tipo (el campo era texto en una versión vieja).
        "mixto": {"nombre": 'a:b "c" \'d\'', "cantidad": "treinta", "quiere": "tal vez", "tipo": "b", "tel": "",
                  "mail": "", "nota": None},
        "sin": {},                                           # sin análisis: fields vacío
        "nulos": {k: None for k in ("nombre", "cantidad", "quiere", "tipo", "tel", "mail")},
    }
    ids = {}
    with api.sessions() as s:
        for i, (key, fields) in enumerate(rows.items()):
            cid = str(uuid.uuid4())
            ids[cid] = key
            s.add(ConversationRow(id=cid, client_id=acme["id"], agent_id=agent["id"], agent_version=2,
                                  channel="voice", status="completed", fields=fields, messages=[],
                                  created_at=AT + datetime.timedelta(minutes=i)))
        s.add(ConversationRow(id=str(uuid.uuid4()), client_id=beta["id"], agent_id=other_agent["id"], channel="voice",
                              status="completed", fields={"nombre": "Ana López"}, messages=[], created_at=AT))
        s.commit()
    return {"agent": agent, "other_agent": other_agent, "user": user, "ids": ids, "beta": beta}


def keys(w, *conds, client=None, **params):
    client = client or w["user"]
    r = client.get(f"{V1}/calls", params={"agent_id": w["agent"]["id"], "field": list(conds), "tz": "UTC", **params})
    assert r.status_code == 200, r.text
    return sorted(w["ids"].get(i["id"], "?") for i in r.json()["items"])


def test_texto_contains_eq_present_empty(world):
    assert keys(world, "nombre:contains:ana") == ["ana"]
    assert keys(world, "nombre:eq:ANA LÓPEZ") == ["ana"]
    assert keys(world, "nombre:present") == ["ana", "beto", "mixto"]
    assert keys(world, "nombre:empty") == ["nulos", "sin"]
    assert keys(world, "mail:contains:@x") == ["ana"]
    assert keys(world, "mail:present") == ["ana"]
    assert keys(world, "mail:empty") == ["beto", "mixto", "nulos", "sin"]


def test_phone_reduce_el_valor_a_digitos(world):
    assert keys(world, "tel:contains:351 123") == ["ana"]
    assert keys(world, "tel:contains:999") == ["beto"]
    assert keys(world, "tel:empty") == ["mixto", "nulos", "sin"]


def test_integer_eq_gte_lte_y_rango(world):
    assert keys(world, "cantidad:eq:10") == ["ana"]
    assert keys(world, "cantidad:gte:3") == ["ana", "beto"]
    assert keys(world, "cantidad:lte:3") == ["beto"]
    assert keys(world, "cantidad:gte:3", "cantidad:lte:9") == ["beto"]
    # El texto "treinta" no matchea ni rompe; sí es un dato presente.
    assert keys(world, "cantidad:present") == ["ana", "beto", "mixto"]
    assert keys(world, "cantidad:empty") == ["nulos", "sin"]


def test_boolean_solo_con_json_booleano(world):
    assert keys(world, "quiere:eq:true") == ["ana"]
    assert keys(world, "quiere:eq:false") == ["beto"]
    assert keys(world, "quiere:present") == ["ana", "beto", "mixto"]
    assert keys(world, "quiere:empty") == ["nulos", "sin"]


def test_choice_ignora_mayusculas_y_ofrece_opciones_de_versiones_viejas(world):
    assert keys(world, "tipo:eq:c") == ["beto"]
    assert keys(world, "tipo:eq:a") == ["ana"]            # la opción solo está en la versión 1
    assert keys(world, "tipo:eq:b") == ["mixto"]


def test_and_entre_condiciones_y_otros_filtros(world):
    assert keys(world, "cantidad:gte:3", "quiere:eq:true") == ["ana"]
    assert keys(world, "cantidad:gte:3", "quiere:eq:true", date_to="2026-10-04") == []


def test_caracteres_especiales_en_el_valor(world):
    assert keys(world, "nombre:contains:100%") == ["beto"]
    assert keys(world, "nombre:contains:%") == ["beto"]       # el % es literal, no comodín
    assert keys(world, "nombre:contains:o_x") == ["beto"]
    assert keys(world, "nombre:contains:_") == ["beto"]
    assert keys(world, 'nombre:eq:a:b "c" \'d\'') == ["mixto"]
    assert keys(world, "nombre:contains:'; drop table conversations; --") == []


def test_catalogo_une_las_versiones(world):
    r = world["user"].get(f"{V1}/agents/{world['agent']['id']}/analysis-fields")
    assert r.status_code == 200, r.text
    got = {f["name"]: f for f in r.json()}
    names = [f["name"] for f in r.json()]
    assert names[:7] == ["nombre", "cantidad", "quiere", "tipo", "tel", "mail", "nota"]   # vigentes y después viejos
    assert [f["current"] for f in r.json()[:7]] == [True] * 6 + [False]
    assert "contact_name" in names                      # de la versión 1, la de la plantilla
    assert got["nota"]["current"] is False and got["nombre"]["current"] is True
    assert got["tipo"]["options"] == ["b", "c", "a"]       # vigentes primero, después las viejas
    assert got["cantidad"]["type"] == "integer" and got["nombre"]["label"] == "nombre"


def test_campo_solo_de_una_version_anterior_se_filtra(world):
    assert keys(world, "nota:eq:vip") == ["beto"]


@pytest.mark.parametrize("cond", [
    "inexistente:eq:x", "cantidad:contains:1", "quiere:eq:quizas", "cantidad:eq:-1", "cantidad:eq:1.5",
    "cantidad:eq", "cantidad", "tel:contains:abc", "tipo:contains:a", f"nombre:eq:{'x' * 201}", "Nombre:eq:x",
    "nombre:foo:x", "nombre:eq:",
])
def test_422_por_filtro_invalido(world, cond):
    r = world["user"].get(f"{V1}/calls", params={"agent_id": world["agent"]["id"], "field": cond})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "invalid_field_filter"


def test_422_seis_condiciones_y_sin_agente(world):
    r = world["user"].get(f"{V1}/calls", params={"agent_id": world["agent"]["id"], "field": ["nombre:present"] * 6})
    assert r.status_code == 422 and r.json()["code"] == "invalid_field_filter"
    r = world["user"].get(f"{V1}/calls", params={"field": "nombre:present"})
    assert r.status_code == 422 and r.json()["code"] == "field_filter_needs_agent"


def test_otro_cliente_da_404(api, admin, world):
    beta_user = client_user(api, admin, world["beta"], email="b@beta.com")
    own = world["other_agent"]["id"]
    # El agente ajeno: 404 en el catálogo y en `field`; el propio, solo lo suyo.
    assert beta_user.get(f"{V1}/agents/{world['agent']['id']}/analysis-fields").status_code == 404
    r = beta_user.get(f"{V1}/calls", params={"agent_id": world["agent"]["id"], "field": "nombre:present"})
    assert r.status_code == 404
    r = beta_user.get(f"{V1}/calls", params={"agent_id": own, "field": "contact_name:present"})
    assert r.status_code == 200 and r.json()["total"] == 0
    # El cliente de acme, con el agente de beta.
    r = world["user"].get(f"{V1}/calls", params={"agent_id": own, "field": "nombre:contains:ana"})
    assert r.status_code == 404
