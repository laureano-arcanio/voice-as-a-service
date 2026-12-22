"""Mensajes (GET /messages): chats y salientes propios en una lista, con el aislamiento entre clientes."""
import datetime
import uuid

import pytest

from app.models import (
    Campaign,
    CampaignContact,
    Contact,
    ConversationRow,
    WaAccount,
    WaMessage,
    WaThread,
)

from .test_api import V1, admin, client_user, make_agent, make_client  # noqa: F401  (admin: fixture)


def T(h, m=0, d=3):
    return datetime.datetime(2026, 10, d, h, m)


def conv(s, client_id, agent_id, when, status="active"):
    c = ConversationRow(id=str(uuid.uuid4()), client_id=client_id, agent_id=agent_id, channel="whatsapp", status=status, fields={},
                        messages=[], created_at=when)
    s.add(c)
    s.flush()
    return c.id


@pytest.fixture
def world(api, admin):
    """Dos clientes. A: cuenta con eco apagado, un chat, avisos, falla, plantilla y eco. B: un aviso."""
    a, b = make_client(admin, "alfa"), make_client(admin, "beta")
    ag_a, ag_b = make_agent(admin, a), make_agent(admin, b)
    w = {"a": a, "b": b}
    with api.sessions() as s:
        acc_a = WaAccount(client_id=a["id"], agent_id=ag_a["id"], phone_number_id="1", waba_id="2",
                          display_phone_number="+54 9 351 000-0001")
        acc_b = WaAccount(client_id=b["id"], agent_id=ag_b["id"], phone_number_id="3", waba_id="4",
                          display_phone_number="+54 9 351 000-0002")
        s.add_all([acc_a, acc_b])
        s.flush()
        chat = conv(s, a["id"], ag_a["id"], T(9))
        closed = conv(s, a["id"], ag_a["id"], T(8), status="completed")
        s.add_all([
            WaThread(conversation_id=chat, account_id=acc_a.id, client_id=a["id"], wa_id="5493515550001",
                     contact_name="Laura", created_at=T(9)),
            WaThread(conversation_id=closed, account_id=acc_a.id, client_id=a["id"], wa_id="5493515550002",
                     created_at=T(8)),
            # Respuesta del agente dentro del chat: no es fila.
            WaMessage(account_id=acc_a.id, client_id=a["id"], conversation_id=chat, direction="out",
                      wa_id="5493515550001", type="text", status="sent", created_at=T(9, 1)),
            WaMessage(wamid="n1", account_id=acc_a.id, client_id=a["id"], conversation_id=chat, direction="out",
                      wa_id="5493515550009", type="team_notice", status="delivered", created_at=T(10),
                      detail={"purpose": "aviso", "person_name": "Ana", "area_name": "Ventas",
                              "template": {"name": "aviso_derivacion", "language": "es", "params": []}}),
            WaMessage(account_id=acc_a.id, client_id=a["id"], direction="out", wa_id="5493515550009",
                      type="team_notice", status="failed", error={"code": 132000}, created_at=T(11)),
            WaMessage(client_id=a["id"], direction="out", wa_id="", type="team_notice", status="not_sent",
                      error={"reason": "account_missing"}, created_at=T(12)),
            # Un worker viejo: sin client_id, el cliente sale de la cuenta.
            WaMessage(wamid="t1", account_id=acc_a.id, direction="out", wa_id="5493515550003", type="template",
                      status="read", created_at=T(13), detail={"purpose": "campana"}),
            # Eco del dueño sin chat y otro dentro del chat.
            WaMessage(account_id=acc_a.id, client_id=a["id"], direction="out", origin="app", wa_id="5493515550004",
                      type="text", status="sent", created_at=T(14)),
            WaMessage(account_id=acc_a.id, client_id=a["id"], conversation_id=chat, direction="out", origin="app",
                      wa_id="5493515550001", type="text", status="sent", created_at=T(14, 5)),
            WaMessage(wamid="b1", account_id=acc_b.id, client_id=b["id"], direction="out", wa_id="5493515559999",
                      type="team_notice", status="sent", created_at=T(15), detail={"person_name": "Beto"}),
            # Sin cliente ni cuenta: solo el admin.
            WaMessage(wamid="x1", direction="out", wa_id="1", type="other", status="sent", created_at=T(16)),
            Contact(client_id=a["id"], phone="+5493515550004", name="Carla Ruiz"),
        ])
        s.commit()
        w.update(acc_a=acc_a.id, acc_b=acc_b.id, chat=chat, ids={m.wamid: m.id for m in s.query(WaMessage) if m.wamid})
    return w


def ids(r):
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()["items"]]


def test_lista_del_admin_ordenada_sin_el_eco_ni_las_respuestas_del_agente(api, admin, world):
    r = admin.get(f"{V1}/messages")
    items = r.json()["items"]
    assert r.json()["total"] == len(items) == 8      # 2 chats, 4 de A, el de B y el sin cliente; sin eco
    assert [i["created_at"] for i in items] == sorted((i["created_at"] for i in items), reverse=True)
    assert {i["type"] for i in items} == {"chat", "team_notice", "template", "other"}
    assert items[0]["id"] == world["ids"]["x1"]


def test_paginado_de_la_union(api, admin, world):
    first = admin.get(f"{V1}/messages?limit=3").json()
    second = admin.get(f"{V1}/messages?limit=3&offset=3").json()
    assert first["total"] == second["total"] == 8
    assert len({i["id"] for i in first["items"] + second["items"]}) == 6
    assert admin.get(f"{V1}/messages?limit=0").status_code == 422
    assert admin.get(f"{V1}/messages?type=nada").status_code == 422


def test_filtros(api, admin, world):
    cid = world["a"]["id"]
    base = f"{V1}/messages?client_id={cid}"
    assert len(ids(admin.get(base))) == 6
    assert {i["kind"] for i in admin.get(base + "&direction=in").json()["items"]} == {"chat"}
    assert len(ids(admin.get(base + "&direction=out"))) == 4
    assert len(ids(admin.get(base + "&type=chat"))) == 2
    assert len(ids(admin.get(base + "&type=team_notice"))) == 3
    assert ids(admin.get(base + "&type=template")) == [world["ids"]["t1"]]
    assert ids(admin.get(base + "&type=app")) == []
    assert ids(admin.get(base + "&status=active")) == [world["chat"]]
    assert len(ids(admin.get(base + "&status=closed"))) == 1
    assert ids(admin.get(base + "&status=read")) == [world["ids"]["t1"]]
    # failed incluye lo que no llegó a Meta.
    failed = admin.get(base + "&status=failed").json()["items"]
    assert sorted(i["status"] for i in failed) == ["failed", "not_sent"]
    assert len(ids(admin.get(base + f"&account_id={world['acc_a']}"))) == 5      # sin el not_sent (sin cuenta)
    assert ids(admin.get(base + "&date_from=2026-10-04")) == []
    assert len(ids(admin.get(base + "&date_from=2026-10-03&date_to=2026-10-03&tz=UTC"))) == 6
    assert admin.get(base + "&tz=Nada/Nada").status_code == 422


def test_la_fila_sin_client_id_se_ve_por_la_cuenta(api, admin, world):
    items = admin.get(f"{V1}/messages?client_id={world['a']['id']}&type=template").json()["items"]
    assert items[0]["client_id"] == world["a"]["id"] and items[0]["business_number"] == "+54 9 351 000-0001"


def test_eco_del_dueno_solo_con_el_ajuste_y_nunca_el_del_chat(api, admin, world):
    cid = world["a"]["id"]
    url = f"{V1}/messages?client_id={cid}&type=app"
    assert ids(admin.get(url)) == []
    with api.sessions() as s:
        s.get(WaAccount, world["acc_a"]).show_owner_messages = True
        s.commit()
    items = admin.get(url).json()["items"]
    assert len(items) == 1 and items[0]["type"] == "app" and items[0]["name"] == "Carla Ruiz"   # contacto de la agenda
    assert len(ids(admin.get(f"{V1}/messages?client_id={cid}"))) == 7
    # Apagarlo los oculta de nuevo.
    with api.sessions() as s:
        s.get(WaAccount, world["acc_a"]).show_owner_messages = False
        s.commit()
    assert ids(admin.get(url)) == []


def test_aislamiento_entre_clientes_y_roles(api, admin, world):
    for role in (None, "admin", "user"):
        user = client_user(api, admin, world["a"], email=f"u{role}@alfa.com", client_role=role)
        items = user.get(f"{V1}/messages").json()["items"]
        assert len(items) == 6 and {i["client_id"] for i in items} == {world["a"]["id"]}
        assert user.get(f"{V1}/messages/{world['ids']['b1']}").status_code == 404
        assert user.get(f"{V1}/messages/{world['ids']['x1']}").status_code == 404
        assert user.get(f"{V1}/messages?client_id={world['b']['id']}").status_code == 403
        assert ids(user.get(f"{V1}/messages?account_id={world['acc_b']}")) == []
        assert user.get(f"{V1}/messages/{world['ids']['n1']}").status_code == 200
    assert api.client.get(f"{V1}/messages").status_code == 401
    # El admin ve todo, lo de un cliente al filtrar, y entrando como el cliente ve lo suyo.
    assert admin.get(f"{V1}/messages/{world['ids']['b1']}").status_code == 200
    assert len(ids(admin.get(f"{V1}/messages?client_id={world['b']['id']}"))) == 1
    as_b = admin.get(f"{V1}/messages", headers={"X-Atentina-Client": world["b"]["id"]})
    assert len(ids(as_b)) == 1


def test_detalle_con_origen_y_campana(api, admin, world):
    with api.sessions() as s:
        camp = Campaign(client_id=world["a"]["id"], agent_id=s.get(WaAccount, world["acc_a"]).agent_id, channel="voice", concurrency=1,
                        name="Octubre")
        s.add(camp)
        s.flush()
        reply = conv(s, world["a"]["id"], None, T(14))
        k = Contact(client_id=world["a"]["id"], phone="+5493515550003", name="Cami")
        s.add(k)
        s.flush()
        s.add(CampaignContact(campaign_id=camp.id, contact_id=k.id, wamid="t1", conversation_id=reply))
        s.get(WaMessage, world["ids"]["t1"]).detail = {"purpose": "campana", "campaign_id": camp.id}
        # Un aviso de A que apunta a una conversación de B: no se devuelve.
        foreign = conv(s, world["b"]["id"], None, T(14))
        s.get(WaMessage, world["ids"]["n1"]).conversation_id = foreign
        s.commit()
        camp_id = camp.id
    d = admin.get(f"{V1}/messages/{world['ids']['t1']}").json()
    assert d["campaign"] == {"id": camp_id, "name": "Octubre"} and d["reply_conversation_id"] == reply
    assert d["name"] == "Cami" and d["detail"]["purpose"] == "campana"
    n = admin.get(f"{V1}/messages/{world['ids']['n1']}").json()
    assert n["conversation_id"] is None and n["origin_kind"] is None and n["area_name"] == "Ventas"
    assert n["template_name"] == "aviso_derivacion"


def test_detalle_con_origen_del_mismo_cliente(api, admin, world):
    d = admin.get(f"{V1}/messages/{world['ids']['n1']}").json()
    assert d["conversation_id"] == world["chat"] and d["origin_kind"] == "chat"
    # Un chat o un eco con conversación no son filas de Mensajes.
    with api.sessions() as s:
        reply = s.query(WaMessage).filter_by(conversation_id=world["chat"], type="text", origin=None).one().id
    assert admin.get(f"{V1}/messages/{reply}").status_code == 404
    assert admin.get(f"{V1}/messages/nope").status_code == 404


def test_el_chat_trae_los_datos_del_reanalisis_y_los_salientes_no(api, admin, world):
    from app.agents.templates import reference_data
    plain = admin.post(f"{V1}/agents", json={"client_id": world["a"]["id"], "name": "Sin análisis", "definition": {
        k: v for k, v in reference_data("sales_discovery").items() if k != "analysis"}}).json()
    with api.sessions() as s:
        row = s.get(ConversationRow, world["chat"])
        row.agent_version, row.analysis_status = 1, "running"
        plain_chat = conv(s, world["a"]["id"], plain["id"], T(7), status="completed")
        s.add(WaThread(conversation_id=plain_chat, account_id=world["acc_a"], client_id=world["a"]["id"],
                       wa_id="5493515550007", created_at=T(7)))
        s.commit()
    items = {i["id"]: i for i in admin.get(f"{V1}/messages").json()["items"]}
    chat = items[world["chat"]]
    assert (chat["has_analysis"], chat["analysis_status"], chat["agent_version"]) == (True, "running", 1)
    assert items[plain_chat]["has_analysis"] is False
    out = items[world["ids"]["n1"]]
    assert (out["has_analysis"], out["analysis_status"], out["agent_version"]) == (False, None, None)


def test_filtra_chats_por_agente_y_datos_sin_los_salientes(api, admin, world):
    with api.sessions() as s:
        row = s.get(ConversationRow, world["chat"])
        agent_id = row.agent_id
        row.fields = {"contact_name": "Laura"}
        s.commit()
    assert ids(admin.get(f"{V1}/messages", params={"agent_id": agent_id, "field": "contact_name:contains:lau"})) == [
        world["chat"]]
    # Con agente, la lista trae solo chats (los salientes no tienen agente ni datos).
    only = admin.get(f"{V1}/messages", params={"agent_id": agent_id}).json()
    assert only["total"] == 2 and {i["type"] for i in only["items"]} == {"chat"}
    assert ids(admin.get(f"{V1}/messages", params={"agent_id": agent_id, "field": "contact_name:empty"})) != [world["chat"]]
    assert admin.get(f"{V1}/messages", params={"field": "contact_name:present"}).status_code == 422
    # Un cliente con el agente del otro: 404.
    user_b = client_user(api, admin, world["b"], email="b@beta.com")
    r = user_b.get(f"{V1}/messages", params={"agent_id": agent_id, "field": "contact_name:present"})
    assert r.status_code == 404
