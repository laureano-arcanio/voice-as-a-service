"""Consumo del chat web (services/web_chat_usage.py): mes en billing_timezone, ventana de 5 min,
cerradas que no cuentan y aislamiento entre clientes."""
import datetime

from app.models import Client, Tier, WebChat, WebWidget
from app.services import web_chat_usage as usage

# 2026-12-10 15:00 UTC (mediodia en Argentina, UTC-3).
NOW = datetime.datetime(2026, 12, 10, 15, 0, 0)


def _client(s, slug="c", **tier_limits) -> Client:
    tier_limits.setdefault("unified_minutes", False)
    client = Client(name=slug.title(), slug=slug, tier=Tier(name=f"t-{slug}", **tier_limits))
    s.add(client)
    s.flush()
    return client


def _chat(s, client, conv, *, created_at=NOW, turns=0, last_user_at=NOW, closed_at=None):
    s.add(WebChat(conversation_id=conv, widget_id="w", client_id=client.id, agent_id="a", turns=turns,
                  created_at=created_at, last_user_at=last_user_at, closed_at=closed_at))


def test_month_counts_in_billing_timezone(sessions):
    with sessions() as s:
        c = _client(s)
        # Nov 30 23:00 UTC = Nov 30 20:00 local: mes anterior.
        _chat(s, c, "a", created_at=datetime.datetime(2026, 11, 30, 23))
        # Dic 1 02:59 UTC = Nov 30 23:59 local: mes anterior aunque en UTC ya sea diciembre.
        _chat(s, c, "b", created_at=datetime.datetime(2026, 12, 1, 2, 59))
        # Dic 1 03:00 UTC = Dic 1 00:00 local: este mes.
        _chat(s, c, "c", created_at=datetime.datetime(2026, 12, 1, 3))
        _chat(s, c, "d", created_at=NOW)
        assert usage.month_conversations(s, c.id, NOW) == 2


def test_month_turns_count_with_their_start_month(sessions):
    with sessions() as s:
        c = _client(s)
        _chat(s, c, "a", turns=3)
        _chat(s, c, "b", turns=5)
        # Una conversacion de Noviembre sigue sumando a Noviembre, no a Diciembre.
        _chat(s, c, "old", created_at=datetime.datetime(2026, 11, 15), turns=100)
        assert usage.month_turns(s, c.id, NOW) == 8


def test_active_window_and_closed_chats(sessions):
    with sessions() as s:
        c = _client(s)
        _chat(s, c, "recent", last_user_at=NOW - datetime.timedelta(minutes=4))
        _chat(s, c, "stale", last_user_at=NOW - datetime.timedelta(minutes=6))
        _chat(s, c, "closed", last_user_at=NOW, closed_at=NOW)
        assert usage.active_chats(s, c.id, NOW) == 1


def test_another_client_does_not_sum_and_all_is_the_global_total(sessions):
    with sessions() as s:
        c1 = _client(s, slug="c1")
        c2 = _client(s, slug="c2")
        _chat(s, c1, "a", turns=2)
        _chat(s, c2, "b", turns=9, last_user_at=NOW - datetime.timedelta(minutes=10))
        _chat(s, c2, "c")
        assert usage.month_conversations(s, c1.id, NOW) == 1
        assert usage.month_turns(s, c1.id, NOW) == 2
        assert usage.active_chats(s, c1.id, NOW) == 1
        # Sin cliente, el tope global cuenta a todos los que tuvieron mensaje en la ventana.
        assert usage.active_chats(s, None, NOW) == 2


def test_usage_reports_used_and_effective_limits(sessions):
    with sessions() as s:
        c = _client(s, max_web_widgets=1, web_chat_conversations_month=30,
                    web_chat_max_concurrent=1, web_chat_turns_month=150)
        s.add(WebWidget(client_id=c.id, agent_id="a1", token="t1"))
        s.add(WebWidget(client_id=c.id, agent_id="a2", token="t2", revoked_at=NOW))
        _chat(s, c, "a", turns=4)
        u = usage.usage(s, c, NOW)
        assert (u.widgets.used, u.widgets.limit) == (1, 1)          # el revocado no cuenta
        assert (u.conversations.used, u.conversations.limit) == (1, 30)
        assert (u.turns.used, u.turns.limit) == (4, 150)
        assert (u.active.used, u.active.limit) == (1, 1)
