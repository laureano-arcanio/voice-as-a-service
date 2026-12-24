"""store de WhatsApp: cliente y detalle de los mensajes salientes, y las fallas previas a Meta (`not_sent`)."""
import pytest
from sqlalchemy.exc import IntegrityError

from app.agents.templates import reference_data
from app.models import Client, Tier, WaMessage
from app.services import agents as agent_service
from app.whatsapp import store


@pytest.fixture
def acc(sessions):
    with sessions() as s:
        tier = Tier(name="T", unified_minutes=False)
        s.add(tier)
        s.flush()
        client = Client(name="Acme", slug="acme", tier_id=tier.id)
        s.add(client)
        s.flush()
        agent = agent_service.create_agent(s, client, name="A", slug="a", description="",
                                           definition=reference_data("demo_booking"), template_id=None, user_id=None)
        s.flush()
        account = store.create_account(s, client_id=client.id, agent_id=agent.id, phone_number_id="1",
                                       waba_id="2", display_phone_number="+1")
        s.commit()
        return client.id, account.id


def test_record_outbound_toma_el_cliente_de_la_cuenta_y_recorta(sessions, acc):
    client_id, account_id = acc
    with sessions() as s:
        msg = store.record_outbound(s, wamid="w1", account_id=account_id, conversation_id=None, wa_id="54",
                                    type="team_notice", detail={"purpose": "aviso", "body": "b" * 5000,
                                    "template": {"name": "t", "language": "es", "params": [{"name": None, "value": "v" * 2000}]}})
        s.commit()
        assert msg.client_id == client_id
        assert len(msg.detail["body"]) == store.BODY_MAX
        assert len(msg.detail["template"]["params"][0]["value"]) == store.VALUE_MAX


def test_record_outbound_completa_la_fila_previa_sin_pisar(sessions, acc):
    client_id, account_id = acc
    with sessions() as s:
        # Un status llegó antes que la respuesta de Meta: fila `other` sin cliente ni detalle.
        store.apply_status(s, wamid="w1", status="delivered", error=None, meta_ts=None, account_id=None, wa_id="54")
        s.commit()
        assert s.query(WaMessage).one().client_id is None
        store.record_outbound(s, wamid="w1", account_id=account_id, conversation_id=None, wa_id="54",
                              type="team_notice", detail={"purpose": "aviso"})
        s.commit()
        msg = s.query(WaMessage).one()
        assert (msg.client_id, msg.detail, msg.status, msg.type) == (client_id, {"purpose": "aviso"}, "delivered",
                                                                    "team_notice")
        store.record_outbound(s, wamid="w1", account_id=account_id, conversation_id=None, wa_id="54",
                              type="team_notice", client_id="otro", detail={"purpose": "otro"})
        s.commit()
        msg = s.query(WaMessage).one()
        assert (msg.client_id, msg.detail) == (client_id, {"purpose": "aviso"})


def test_record_not_sent_y_entrante_con_cliente(sessions, acc):
    client_id, account_id = acc
    with sessions() as s:
        msg = store.record_not_sent(s, client_id=client_id, account_id=None, wa_id="", type="team_notice",
                                    conversation_id=None, reason="no_template", detail={"purpose": "aviso"})
        s.commit()
        assert (msg.wamid, msg.status, msg.error, msg.client_id, msg.account_id, msg.direction) == (
            None, "not_sent", {"reason": "no_template"}, client_id, None, "out")
        assert store.record_inbound(s, wamid="in1", account_id=account_id, wa_id="54", type="text", meta_ts=None)
        assert s.query(WaMessage).filter_by(wamid="in1").one().client_id == client_id


def _archive(s, account_id):
    from app.db import utcnow
    from app.models import WaAccount
    row = s.get(WaAccount, account_id)
    row.archived_at, row.active = utcnow(), False
    s.commit()


def test_cuenta_archivada_no_existe_para_la_operacion(sessions, acc, monkeypatch):
    """get_account, account_by_pnid, list_accounts y accounts_by_waba ignoran la archivada; token_for da "" aunque
    la cuenta use el token de la plataforma; el numero queda libre para otra fila."""
    from app.config import settings
    from app.models import WaAccount
    client_id, account_id = acc
    monkeypatch.setattr(settings, "wa_access_token", "EAAG-token-de-la-plataforma")
    with sessions() as s:
        row = s.get(WaAccount, account_id)
        assert store.token_for(row) == "EAAG-token-de-la-plataforma"
        _archive(s, account_id)
        row = s.get(WaAccount, account_id)
        assert store.get_account(s, account_id) is None
        assert store.account_by_pnid(s, "1") is None
        assert store.list_accounts(s) == [] and store.list_accounts(s, client_id) == []
        assert store.accounts_by_waba(s, "2") == []
        assert store.token_for(row) == ""
        # El mismo phone_number_id se vuelve a dar de alta en una fila nueva (indice unico parcial).
        again = store.create_account(s, client_id=client_id, agent_id=row.agent_id, phone_number_id="1",
                                     waba_id="2", display_phone_number="+1")
        s.commit()
        assert again.id != account_id
        assert store.account_by_pnid(s, "1").id == again.id
        assert [a.id for a in store.list_accounts(s)] == [again.id]
        # Dos vivas con el mismo numero, no.
        with pytest.raises(IntegrityError):
            s.add(WaAccount(client_id=client_id, agent_id=row.agent_id, phone_number_id="1", waba_id="2",
                            display_phone_number="+1"))
            s.flush()


def test_archived_pin_es_del_mismo_cliente_y_la_ultima(sessions, acc, monkeypatch):
    import datetime

    from cryptography.fernet import Fernet

    from app.config import settings
    from app.models import WaAccount
    from app.whatsapp import crypto
    monkeypatch.setattr(settings, "wa_token_key", Fernet.generate_key().decode())
    client_id, account_id = acc
    with sessions() as s:
        row = s.get(WaAccount, account_id)
        row.pin_enc = crypto.encrypt("111111")
        _archive(s, account_id)
        assert store.archived_pin(s, "1", client_id) == "111111"
        assert store.archived_pin(s, "1", "otro-cliente") is None
        assert store.archived_pin(s, "9", client_id) is None
        newer = store.create_account(s, client_id=client_id, agent_id=row.agent_id, phone_number_id="1",
                                     waba_id="2", display_phone_number="+1")
        newer.pin_enc = crypto.encrypt("222222")
        s.commit()
        # La viva no cuenta; archivada despues, gana la mas nueva.
        assert store.archived_pin(s, "1", client_id) == "111111"
        _archive(s, newer.id)
        newer.archived_at = row.archived_at + datetime.timedelta(seconds=1)
        s.commit()
        assert store.archived_pin(s, "1", client_id) == "222222"


def test_apply_status_qr_sin_fila_no_crea_huerfana(sessions):
    wamid = "qr" + "a" * 30 + ":3EB0ABC"
    with sessions() as s:
        store.apply_status(s, wamid=wamid, status="delivered", error=None, meta_ts=None, account_id=None, wa_id="54")
        s.commit()
        assert s.query(WaMessage).count() == 0
