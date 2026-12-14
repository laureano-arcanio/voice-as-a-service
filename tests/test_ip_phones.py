"""Teléfonos IP del equipo (docs/features/TELEFONOS_IP.md): la cuenta de la persona, su archivo de cuentas para
Asterisk y el estado que reporta (app/services/ip_phones.py)."""
import os
import re
import time

import pytest

from app.config import settings
from app.models import Client, TeamMember
from app.services import ip_phones

from .test_api import V1, admin, client_user, make_client  # noqa: F401  (admin: fixture)

USER = re.compile(r"^tel[0-9a-f]{12}$")
MD5 = re.compile(r"^[0-9a-f]{32}$")


@pytest.fixture
def spool(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "call_recordings_dir", tmp_path)
    return tmp_path / "line-spool" / "phones"


def member(api, admin, client, **body):
    r = admin.post(f"{V1}/team", params={"client_id": client["id"]}, json={"name": "Fanvil", **body})
    assert r.status_code == 201, r.text
    return r.json()


def accounts(spool):
    return (spool / "accounts").read_text() if (spool / "accounts").is_file() else ""


def test_create_person_with_ip_phone_and_the_credentials_once(api, admin, spool):
    c = make_client(admin)
    person = member(api, admin, c, ip_phone=True)
    assert person["phone"] is None
    user = person["ip_phone"]["user"]
    assert USER.fullmatch(user) and person["ip_phone"]["status"] == "unknown"
    # El archivo de cuentas para Asterisk ya tiene la cuenta (md5 de la clave, sin la clave).
    lines = accounts(spool).splitlines()
    assert len(lines) == 1 and lines[0].split()[0] == user
    assert MD5.fullmatch(lines[0].split()[1])

    # Los datos para cargar en el teléfono: una vez, con TLS y SRTP.
    r = admin.post(f"{V1}/team/{person['id']}/ip-phone")
    assert r.status_code == 200, r.text
    data = r.json()
    assert (data["host"], data["port"]) == ("sip.atentina.com.ar", 5062)
    assert (data["transport"], data["srtp"], data["codec"]) == ("tls", True, "PCMA")
    assert data["user"] == user and len(data["password"]) == 24
    # La clave no vuelve en la lista (ni en el MCP).
    listing = admin.get(f"{V1}/team", params={"client_id": c["id"]}).json()
    assert data["password"] not in str(listing)
    assert listing[0]["ip_phone"] == {"user": user, "status": "unknown"}

    # Regenerar: misma cuenta, otra clave (el md5 del archivo cambia) y la clave vieja no vuelve.
    with api.sessions() as s:
        before = s.query(TeamMember).filter_by(client_id=c["id"]).one().ip_phone_md5
    again = admin.post(f"{V1}/team/{person['id']}/ip-phone").json()
    assert again["user"] == user and again["password"] != data["password"]
    with api.sessions() as s:
        after = s.query(TeamMember).filter_by(client_id=c["id"]).one().ip_phone_md5
    assert after != before and accounts(spool).splitlines()[0].split()[1] == after


def test_remove_ip_phone_needs_another_destination(api, admin, spool):
    c = make_client(admin)
    only = member(api, admin, c, ip_phone=True)
    r = admin.delete(f"{V1}/team/{only['id']}/ip-phone")
    assert (r.status_code, r.json()["code"]) == (422, "no_destination")
    assert accounts(spool)                            # no se tocó
    # Con celular, se puede quitar: el archivo deja solo la otra cuenta y la persona conserva el teléfono.
    with_phone = member(api, admin, c, phone="3516775617", ip_phone=True)
    assert admin.delete(f"{V1}/team/{with_phone['id']}/ip-phone").status_code == 204
    assert [line.split()[0] for line in accounts(spool).splitlines()] == [only["ip_phone"]["user"]]
    person = next(m for m in admin.get(f"{V1}/team", params={"client_id": c["id"]}).json()
                  if m["id"] == with_phone["id"])
    assert person["ip_phone"] is None and person["phone"] == "+5493516775617"
    # Sin teléfono IP, el DELETE no tiene nada que quitar.
    r = admin.delete(f"{V1}/team/{with_phone['id']}/ip-phone")
    assert (r.status_code, r.json()["code"]) == (422, "no_ip_phone")


def test_deleting_the_person_drops_its_account(api, admin, spool):
    c = make_client(admin)
    person = member(api, admin, c, phone="3516775617", ip_phone=True)
    assert accounts(spool)
    assert admin.delete(f"{V1}/team/{person['id']}").status_code == 204
    assert accounts(spool) == ""


def test_ip_phone_does_not_let_another_client_or_a_user(api, admin, spool):
    c = make_client(admin)
    person = member(api, admin, c, ip_phone=True)
    other = make_client(admin, slug="otro")
    other_admin = client_user(api, admin, other, email="otra@otro.com")
    for method in ("post", "delete"):
        assert getattr(other_admin, method)(f"{V1}/team/{person['id']}/ip-phone").status_code == 404
    # Un Usuario (no Admin) del cliente tampoco.
    user = client_user(api, admin, c, email="operador@acme.com", client_role="user")
    r = user.post(f"{V1}/team/{person['id']}/ip-phone")
    assert (r.status_code, r.json()["code"]) == (403, "client_admin_required")
    assert user.delete(f"{V1}/team/{person['id']}/ip-phone").status_code == 403
    assert accounts(spool)                            # nada cambió


def test_ip_phone_data_is_panel_only(api, admin, spool):
    c = make_client(admin)
    person = member(api, admin, c, ip_phone=True)
    key = admin.post(f"{V1}/clients/{c['id']}/api-keys", json={"name": "crm"}).json()["key"]
    hdr = {"Authorization": f"Bearer {key}"}
    # Una API key (Admin del cliente) no recibe la clave ni puede quitarla: solo la sesión del panel.
    r = api.client.post(f"{V1}/team/{person['id']}/ip-phone", headers=hdr)
    assert (r.status_code, r.json()["code"]) == (403, "panel_user_required")
    r = api.client.delete(f"{V1}/team/{person['id']}/ip-phone", headers=hdr)
    assert (r.status_code, r.json()["code"]) == (403, "panel_user_required")
    assert accounts(spool)


def test_ip_phone_counts_for_the_plan(api, admin, spool):
    c = make_client(admin, max_team_members=1)
    member(api, admin, c, ip_phone=True)
    r = admin.post(f"{V1}/team", params={"client_id": c["id"]}, json={"name": "Otra", "ip_phone": True})
    assert (r.status_code, r.json()["code"]) == (429, "team_members_limit")


def test_accounts_follow_the_database(api, admin, spool):
    c = make_client(admin)
    one = member(api, admin, c, ip_phone=True)
    two = member(api, admin, c, phone="3516775617", ip_phone=True)
    inactive = make_client(admin, slug="inactivo")
    three = member(api, admin, inactive, ip_phone=True)
    with api.sessions() as s:
        assert ip_phones.reconcile(s) is False       # ya estaba (se escribió en el alta)
        assert ip_phones.reconcile(s) is False
    assert sorted(line.split()[0] for line in accounts(spool).splitlines()) == sorted(
        [one["ip_phone"]["user"], two["ip_phone"]["user"], three["ip_phone"]["user"]])
    # Un cliente inactivo queda afuera; al reactivarlo vuelve. El reconcile es idempotente.
    with api.sessions() as s:
        s.get(Client, inactive["id"]).active = False
        s.commit()
        assert ip_phones.reconcile(s) is True
        assert three["ip_phone"]["user"] not in accounts(spool)
        assert ip_phones.reconcile(s) is False
        s.get(Client, inactive["id"]).active = True
        s.commit()
        assert ip_phones.reconcile(s) is True
        assert three["ip_phone"]["user"] in accounts(spool)


def test_deactivating_or_deleting_the_client_drops_the_account(api, admin, spool):
    c = make_client(admin)
    person = member(api, admin, c, phone="3516775617", ip_phone=True)
    user = person["ip_phone"]["user"]
    assert user in accounts(spool)
    # Desactivar el cliente: la cuenta sale en la misma llamada, sin esperar el reconcile del minuto.
    assert admin.patch(f"{V1}/clients/{c['id']}", json={"active": False}).status_code == 200
    assert accounts(spool) == ""
    # Reactivarlo la vuelve a escribir.
    assert admin.patch(f"{V1}/clients/{c['id']}", json={"active": True}).status_code == 200
    assert user in accounts(spool)
    # Borrar el cliente: se va con él.
    assert admin.delete(f"{V1}/clients/{c['id']}").status_code == 204
    assert accounts(spool) == ""


def test_status_online_offline_and_stale(api, admin, spool):
    c = make_client(admin)
    one = member(api, admin, c, ip_phone=True)
    two = member(api, admin, c, phone="3516775617", ip_phone=True)
    spool.mkdir(parents=True, exist_ok=True)
    user_one, user_two = one["ip_phone"]["user"], two["ip_phone"]["user"]
    (spool / "status").write_text(f"{user_one} online\n{user_two} offline\ntelno-es-una-cuenta x\n")
    status = {m["id"]: m["ip_phone"]["status"] for m in admin.get(f"{V1}/team", params={"client_id": c["id"]}).json()}
    assert status == {one["id"]: "online", two["id"]: "offline"}
    # Más de 60 s sin que Asterisk lo reescriba: sin datos.
    old = time.time() - ip_phones.STATUS_MAX_AGE_SECONDS - 5
    os.utime(spool / "status", (old, old))
    status = {m["id"]: m["ip_phone"]["status"] for m in admin.get(f"{V1}/team", params={"client_id": c["id"]}).json()}
    assert set(status.values()) == {"unknown"}
