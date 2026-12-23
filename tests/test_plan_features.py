"""Funciones por plan (docs/ARQUITECTURA.md): GET /plan/features y el corte de WhatsApp."""
from app.models import WaAccount
from app.whatsapp.service import WhatsAppService

from .test_api import V1, admin, client_user, make_agent, make_client, make_tier  # noqa: F401  (admin: fixture)
from .test_whatsapp_api import SECRET, account_body, token_key  # noqa: F401  (token_key: fixture)

FREE = dict(name="Free", price_ars=0, outbound_minutes=0, max_phone_numbers=0, campaign_channels=[], whatsapp=False,
            max_contacts=0, max_team_members=0, max_call_links=1)


def features(user, **params):
    r = user.get(f"{V1}/plan/features", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_free_plan_blocks_with_the_plans_that_have_it(api, admin):
    c = make_client(admin, tier=make_tier(admin, **FREE))
    make_tier(admin, name="A medida", outbound_minutes=5000, max_phone_numbers=6, campaign_channels=["whatsapp"])
    make_tier(admin, name="Sucursal", price_ars=99000, public=True, sort=2, outbound_minutes=1200, max_phone_numbers=3,
              campaign_channels=["whatsapp"])
    make_tier(admin, name="Mostrador", price_ars=29000, public=True, sort=1, outbound_minutes=300, max_phone_numbers=1,
              campaign_channels=[], max_team_members=0)
    make_tier(admin, name="Otro gratis", price_ars=0)
    out = features(client_user(api, admin, c))
    assert (out["tier_name"], out["free"]) == ("Free", True)
    f = out["features"]
    assert {k for k, v in f.items() if v["enabled"]} == {"call_links"}
    # Los que se venden primero, por su orden; sin el suyo, los gratis ni los que no la tienen.
    assert f["outbound_calls"]["reason"] == ("Disponible en los planes Mostrador, Sucursal y A medida, "
                                             "con números asignados.")
    assert f["campaigns_whatsapp"]["reason"] == "Disponible en los planes Sucursal y A medida."
    assert f["team"]["reason"] == "Disponible en los planes Sucursal y A medida."
    assert f["campaigns_voice"]["reason"] == "Escribinos y la sumamos a tu plan."


def test_internal_tier_is_not_an_upgrade_by_mark_not_by_name(api, admin):
    c = make_client(admin, tier=make_tier(admin, **FREE))
    make_tier(admin, name="Casa", internal=True, price_ars=None, outbound_minutes=5000, max_phone_numbers=6)
    make_tier(admin, name="Interno", outbound_minutes=5000, max_phone_numbers=6)     # sin la marca: se ofrece
    f = features(client_user(api, admin, c))["features"]
    assert f["outbound_calls"]["reason"] == "Disponible en el plan Interno, con números asignados."


def test_paid_plan_without_numbers_has_no_outbound(api, admin):
    c = make_client(admin, outbound_minutes=300, campaign_channels=["voice"])
    f = features(admin, client_id=c["id"])["features"]
    assert f["outbound_calls"] == {"enabled": False, "reason": "Hace falta un número asignado a tu cuenta."}
    assert f["campaigns_voice"]["enabled"] and not f["campaigns_whatsapp"]["enabled"]
    assert f["whatsapp"]["enabled"] and f["team"]["enabled"] and f["contacts"]["enabled"]
    admin.post(f"{V1}/phone-numbers", json={"client_id": c["id"], "e164": "+541152630861"}).raise_for_status()
    assert features(admin, client_id=c["id"])["features"]["outbound_calls"] == {"enabled": True, "reason": None}


def test_outbound_calls_follows_the_unified_pool(api, admin):
    # Unificado con 0 salientes y 300 de bolsa: las salientes salen de la bolsa, no de outbound_minutes.
    c = make_client(admin, tier=make_tier(admin, name="Unificado", unified_minutes=True, call_minutes=300,
                                          outbound_minutes=0, max_phone_numbers=1))
    admin.post(f"{V1}/phone-numbers", json={"client_id": c["id"], "e164": "+541152630861"}).raise_for_status()
    assert features(admin, client_id=c["id"])["features"]["outbound_calls"]["enabled"]
    # En separado, 0 salientes sigue siendo "no incluido".
    c2 = make_client(admin, slug="sep", tier=make_tier(admin, name="Separado", unified_minutes=False,
                                                       call_minutes=300, outbound_minutes=0, max_phone_numbers=1))
    admin.post(f"{V1}/phone-numbers", json={"client_id": c2["id"], "e164": "+541152630862"}).raise_for_status()
    assert not features(admin, client_id=c2["id"])["features"]["outbound_calls"]["enabled"]


def test_adjustment_opens_a_feature(api, admin):
    c = make_client(admin, tier=make_tier(admin, **FREE))
    r = admin.post(f"{V1}/clients/{c['id']}/limit-adjustments",
                   json={"field": "max_team_members", "mode": "set", "value": 2})
    assert r.status_code == 201, r.text
    assert features(admin, client_id=c["id"])["features"]["team"]["enabled"]


def test_admin_needs_client_id(admin):
    assert admin.get(f"{V1}/plan/features").status_code == 422


def test_whatsapp_account_needs_plan(api, admin):
    c = make_client(admin, tier=make_tier(admin, **FREE))
    agent = make_agent(admin, c, template="demo_booking")
    r = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent, access_token=SECRET))
    assert (r.status_code, r.json()["code"]) == (429, "whatsapp_not_in_plan")


def test_messages_ignored_when_plan_drops_whatsapp(api, admin):
    tier = make_tier(admin, name="Pyme")
    c = make_client(admin, tier=tier)
    agent = make_agent(admin, c, template="demo_booking")
    account_id = admin.post(f"{V1}/whatsapp/accounts", json=account_body(c, agent, access_token=SECRET)).json()["id"]
    with api.sessions() as s:
        assert WhatsAppService._why_ignore(None, s, s.get(WaAccount, account_id), "5493510000000") is None
    admin.patch(f"{V1}/tiers/{tier['id']}", json={"whatsapp": False}).raise_for_status()
    with api.sessions() as s:
        assert WhatsAppService._why_ignore(None, s, s.get(WaAccount, account_id), "5493510000000") == "plan sin WhatsApp"


def test_advanced_reports_by_plan(api, admin):
    """Reportes completos (docs/features/REPORTES.md): Free no; el plan con advanced_reports, si."""
    free = make_client(admin, tier=make_tier(admin, **FREE))
    make_tier(admin, name="Mostrador", price_ars=29000, public=True, sort=1, advanced_reports=True)
    f = features(admin, client_id=free["id"])["features"]["advanced_reports"]
    assert f == {"enabled": False, "reason": "Disponible en el plan Mostrador."}
    paid = make_tier(admin, name="Sucursal", price_ars=99000, advanced_reports=True)
    assert paid["advanced_reports"] is True
    c = make_client(admin, slug="pago", tier=paid)
    assert features(admin, client_id=c["id"])["features"]["advanced_reports"]["enabled"]
    r = admin.patch(f"{V1}/tiers/{paid['id']}", json={"advanced_reports": False})
    assert r.status_code == 200 and r.json()["advanced_reports"] is False
    assert not features(admin, client_id=c["id"])["features"]["advanced_reports"]["enabled"]


def test_web_chat_by_plan(api, admin):
    """Chat web (docs/features/CHAT_WEB.md): sin widgets no se incluye; con `max_web_widgets != 0`, si."""
    c = make_client(admin, tier=make_tier(admin, **FREE))
    make_tier(admin, name="Mostrador", price_ars=29000, public=True, sort=1, max_web_widgets=None)
    f = features(admin, client_id=c["id"])["features"]["web_chat"]
    assert f == {"enabled": False, "reason": "Disponible en el plan Mostrador."}
    paid = make_tier(admin, name="Sucursal", price_ars=99000, max_web_widgets=None)
    assert paid["max_web_widgets"] is None
    c2 = make_client(admin, slug="pago", tier=paid)
    assert features(admin, client_id=c2["id"])["features"]["web_chat"]["enabled"]
    r = admin.patch(f"{V1}/tiers/{paid['id']}", json={"max_web_widgets": 0})
    assert r.status_code == 200 and r.json()["max_web_widgets"] == 0
    assert not features(admin, client_id=c2["id"])["features"]["web_chat"]["enabled"]


def test_whatsapp_qr_by_plan(api, admin):
    """WhatsApp por QR (docs/features/WHATSAPP_QR.md): ningun plan lo incluye por defecto (0); se habilita
    por plan o con un ajuste del cliente."""
    c = make_client(admin, tier=make_tier(admin, **{**FREE, "whatsapp": True}))
    free = admin.get(f"{V1}/tiers/{c['tier']['id']}").json()
    assert free["max_wa_qr_accounts"] == 0
    assert features(admin, client_id=c["id"])["features"]["whatsapp_qr"] == {
        "enabled": False, "reason": "Escribinos y la sumamos a tu plan."}
    make_tier(admin, name="Mostrador", price_ars=29000, public=True, sort=1, max_wa_qr_accounts=1)
    f = features(admin, client_id=c["id"])["features"]["whatsapp_qr"]
    assert f == {"enabled": False, "reason": "Disponible en el plan Mostrador."}
    paid = make_tier(admin, name="Sucursal", price_ars=99000, max_wa_qr_accounts=None)
    assert paid["max_wa_qr_accounts"] is None
    c2 = make_client(admin, slug="pago", tier=paid)
    assert features(admin, client_id=c2["id"])["features"]["whatsapp_qr"]["enabled"]
    r = admin.patch(f"{V1}/tiers/{paid['id']}", json={"max_wa_qr_accounts": 0})
    assert r.status_code == 200 and r.json()["max_wa_qr_accounts"] == 0
    assert not features(admin, client_id=c2["id"])["features"]["whatsapp_qr"]["enabled"]
    r = admin.post(f"{V1}/clients/{c['id']}/limit-adjustments",
                   json={"field": "max_wa_qr_accounts", "mode": "set", "value": 1})
    assert r.status_code == 201, r.text
    assert features(admin, client_id=c["id"])["features"]["whatsapp_qr"]["enabled"]


def test_knowledge_by_plan(api, admin):
    """Base de conocimiento (docs/features/CONOCIMIENTO.md): sin entradas no se incluye; con `!= 0`, si."""
    c = make_client(admin, tier=make_tier(admin, **FREE))
    free = admin.get(f"{V1}/tiers/{c['tier']['id']}").json()
    assert free["max_knowledge_entries"] == 0
    assert features(admin, client_id=c["id"])["features"]["knowledge"] == {
        "enabled": False, "reason": "Escribinos y la sumamos a tu plan."}
    make_tier(admin, name="Mostrador", price_ars=29000, public=True, sort=1, max_knowledge_entries=10)
    assert features(admin, client_id=c["id"])["features"]["knowledge"] == {
        "enabled": False, "reason": "Disponible en el plan Mostrador."}
    paid = make_tier(admin, name="Sucursal", price_ars=99000, max_knowledge_entries=None)
    assert paid["max_knowledge_entries"] is None
    c2 = make_client(admin, slug="pago", tier=paid)
    assert features(admin, client_id=c2["id"])["features"]["knowledge"]["enabled"]
    r = admin.patch(f"{V1}/tiers/{paid['id']}", json={"max_knowledge_entries": 0})
    assert r.status_code == 200 and r.json()["max_knowledge_entries"] == 0
    assert not features(admin, client_id=c2["id"])["features"]["knowledge"]["enabled"]
    r = admin.post(f"{V1}/clients/{c['id']}/limit-adjustments",
                   json={"field": "max_knowledge_entries", "mode": "set", "value": 5})
    assert r.status_code == 201, r.text
    assert features(admin, client_id=c["id"])["features"]["knowledge"]["enabled"]


def test_whatsapp_qr_needs_whatsapp_in_plan(api, admin):
    """Sin WhatsApp en el plan no hay QR aunque tenga cupo (2 o NULL)."""
    make_tier(admin, name="Con QR", price_ars=29000, public=True, sort=1, max_wa_qr_accounts=1)
    for slug, cap in (("qr_sinwa", 2), ("qr_sinwa_null", None)):
        c = make_client(admin, slug=slug, whatsapp=False, max_wa_qr_accounts=cap)
        assert features(admin, client_id=c["id"])["features"]["whatsapp_qr"] == {
            "enabled": False, "reason": "Tu plan no incluye WhatsApp."}

