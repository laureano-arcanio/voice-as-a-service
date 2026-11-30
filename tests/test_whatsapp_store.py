"""store de WhatsApp: cliente y detalle de los mensajes salientes, y las fallas previas a Meta (`not_sent`)."""
import pytest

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
