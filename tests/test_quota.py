import datetime

import pytest
from sqlalchemy import select

from app.models import CallMode, CallRow, CallStatus, Client, ConversationRow, HandoffLeg, PhoneNumber, Tier
from app.services import quota
from app.services.errors import QuotaExceeded

UTC = datetime.UTC


def naive_utc(*args) -> datetime.datetime:
    """Como guarda la base: UTC sin zona."""
    return datetime.datetime(*args, tzinfo=UTC).replace(tzinfo=None)


def test_month_bounds_in_billing_timezone():
    # 1-oct 01:00 UTC es todavia 30-sep en Buenos Aires (UTC-3).
    start, end = quota.month_bounds(datetime.datetime(2026, 10, 1, 1, 0, tzinfo=UTC))
    assert (start, end) == (naive_utc(2026, 9, 1, 3), naive_utc(2026, 10, 1, 3))
    assert quota.month_bounds(month="2026-12") == (naive_utc(2026, 12, 1, 3), naive_utc(2027, 1, 1, 3))


def _client(s, slug="c", **limits) -> Client:
    limits.setdefault("unified_minutes", False)
    tier = Tier(name=f"t-{slug}", **limits)
    client = Client(name=slug, slug=slug, tier=tier)
    s.add(client)
    s.flush()
    return client


def _call(s, client, mode, status, started_ago=None, duration=0, created_ago=0, number=None):
    now = datetime.datetime.now(UTC).replace(tzinfo=None)
    conv = ConversationRow(id=f"c{len(s.new) + s.query(ConversationRow).count()}", client_id=client.id,
                           status="active", fields={}, messages=[])
    s.add(conv)
    s.add(CallRow(conversation_id=conv.id, client_id=client.id, mode=mode, status=status, duration_seconds=duration,
                  phone_number_id=number.id if number else None,
                  started_at=None if started_ago is None else now - datetime.timedelta(seconds=started_ago),
                  created_at=now - datetime.timedelta(seconds=created_ago)))
    s.flush()


def _leg(s, client, billed_seconds, started_ago=500):
    """Un tramo de derivacion cerrado, cobrado por minuto iniciado."""
    now = datetime.datetime.now(UTC).replace(tzinfo=None)
    conv = ConversationRow(id=f"leg{len(s.new) + s.query(ConversationRow).count()}", client_id=client.id,
                           status="active", fields={}, messages=[])
    s.add(conv)
    s.flush()
    answered = now - datetime.timedelta(seconds=started_ago)
    s.add(HandoffLeg(client_id=client.id, conversation_id=conv.id, phone="+5493511111111", result="connected",
                     created_at=answered, answered_at=answered, connected_at=answered,
                     ended_at=answered + datetime.timedelta(seconds=billed_seconds), billed_seconds=billed_seconds))
    s.flush()


def test_unified_pool_sums_inbound_web_outbound_direct_and_legs(sessions):
    with sessions() as s:
        c = _client(s, unified_minutes=True, call_minutes=10, inbound_minutes=100, outbound_minutes=0)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=120)
        _call(s, c, CallMode.web, CallStatus.finalizada, started_ago=500, duration=60)
        _call(s, c, CallMode.saliente, CallStatus.finalizada, started_ago=500, duration=60)
        _call(s, c, CallMode.directa, CallStatus.finalizada, started_ago=500, duration=60)
        _leg(s, c, billed_seconds=60)
        start, end = quota.month_bounds()
        assert quota.used_seconds(s, c.id, CallMode.entrante, start, end) == 3 * 60
        assert quota.used_seconds(s, c.id, CallMode.saliente, start, end) == 3 * 60
        # 10 min de bolsa: lo usado por los dos sentidos son 6 min y quedan 4, en cualquiera de las dos.
        assert quota.used_for_limit(s, c.id, CallMode.entrante, start, end) == 6 * 60
        assert quota.remaining_seconds(s, c, CallMode.entrante) == 4 * 60
        assert quota.remaining_seconds(s, c, CallMode.saliente) == 4 * 60
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=240)
        for mode in (CallMode.entrante, CallMode.saliente):
            with pytest.raises(QuotaExceeded) as e:
                quota.admit(s, c.id, mode)
            assert e.value.code == f"{quota.MINUTE_MODES[mode]}_minutes"
            assert "No quedan minutos del plan este mes" in str(e.value)


def test_separated_pools_still_count_by_side(sessions):
    with sessions() as s:
        c = _client(s, inbound_minutes=10, outbound_minutes=0)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=240)
        start, end = quota.month_bounds()
        assert quota.used_for_limit(s, c.id, CallMode.entrante, start, end) == 4 * 60
        assert quota.remaining_seconds(s, c, CallMode.entrante) == 6 * 60
        with pytest.raises(QuotaExceeded) as e:
            quota.admit(s, c.id, CallMode.saliente)
        assert e.value.code == "outbound_minutes"
        assert "minutos salientes" in str(e.value)


@pytest.mark.parametrize("unified", [True, False])
def test_derived_inbound_pays_the_inbound_and_the_leg(sessions, unified):
    """La entrante derivada paga entrante por toda la llamada y saliente por el tramo (61 s + 61 s = 4 min)."""
    with sessions() as s:
        c = _client(s, unified_minutes=unified, call_minutes=10, inbound_minutes=4, outbound_minutes=4)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=61)
        _leg(s, c, billed_seconds=61)
        start, end = quota.month_bounds()
        assert quota.used_seconds(s, c.id, CallMode.entrante, start, end) == 2 * 60
        assert quota.used_seconds(s, c.id, CallMode.saliente, start, end) == 2 * 60
        if unified:
            assert quota.remaining_seconds(s, c, CallMode.entrante) == 6 * 60
            assert quota.remaining_seconds(s, c, CallMode.saliente) == 6 * 60
        else:
            assert quota.remaining_seconds(s, c, CallMode.entrante) == 2 * 60
            assert quota.remaining_seconds(s, c, CallMode.saliente) == 2 * 60


def test_unified_running_call_keeps_the_minute_it_started(sessions):
    with sessions() as s:
        c = _client(s, unified_minutes=True, call_minutes=1)
        _call(s, c, CallMode.entrante, CallStatus.en_curso, started_ago=10)
        assert quota.remaining_seconds(s, c, CallMode.entrante) == 0
        assert quota.remaining_seconds(s, c, CallMode.saliente) == 0
        assert 45 <= quota.remaining_seconds(s, c, CallMode.saliente, running_exact=True) <= 50


def test_handoff_check_on_the_pool_with_running_exact(sessions):
    with sessions() as s:
        c = _client(s, unified_minutes=True, call_minutes=1)
        _call(s, c, CallMode.entrante, CallStatus.en_curso, started_ago=40)
        assert quota.handoff_check(s, c.id) == "outbound_minutes"          # el minuto ya se desconto
        assert quota.handoff_check(s, c.id, running_exact=True) is None    # todavia quedan segundos


def test_ip_phone_legs_do_not_occupy_anura_channels(sessions, monkeypatch):
    """Canales y minutos van por separado: un tramo a un telefono IP no ocupa canal y sin minutos salientes no
    se intenta (ni a un telefono IP)."""
    now = datetime.datetime.now(UTC).replace(tzinfo=None)
    with sessions() as s:
        c = _client(s, outbound_minutes=0)
        conv = ConversationRow(id="ipleg", client_id=c.id, status="active", fields={}, messages=[])
        s.add(conv)
        s.flush()
        s.add_all([
            HandoffLeg(client_id=c.id, conversation_id=conv.id, phone="tel000000000001", result="no_answer",
                       created_at=now, ip_phone=True),
            HandoffLeg(client_id=c.id, conversation_id=conv.id, phone="+5493511111111", result="no_answer",
                       created_at=now)])
        s.flush()
        assert quota.busy_channels(s, now) == 1
        monkeypatch.setattr(quota.settings, "anura_channels", 2)
        assert quota.channels_full(s, now) is False
        monkeypatch.setattr(quota.settings, "anura_channels", 1)
        assert quota.channels_full(s, now) is True
        assert quota.handoff_check(s, c.id) == "outbound_minutes"


def test_usage_shows_the_pool_and_the_breakdown(sessions):
    from app.api.routers.clients import _minutes

    with sessions() as s:
        c = _client(s, unified_minutes=True, call_minutes=10, inbound_minutes=1, outbound_minutes=1)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=120)
        _call(s, c, CallMode.saliente, CallStatus.finalizada, started_ago=500, duration=60)
        u = quota.usage(s, c)
        assert u.unified_minutes and u.minutes is not None
        assert (u.minutes.used_seconds, u.minutes.limit_minutes) == (3 * 60, 10)
        assert u.minutes.projected_seconds is not None and u.minutes.pool_used_seconds is None
        assert (u.inbound.limit_minutes, u.inbound.pool_used_seconds) == (10, 3 * 60)
        assert (u.outbound.limit_minutes, u.outbound.pool_used_seconds) == (10, 3 * 60)
        assert u.inbound.projected_seconds is None and u.outbound.projected_seconds is None
        # El desglose lleva el tope compartido y el restante compartido, no el del sentido.
        assert (_minutes(u.inbound).remaining_minutes, _minutes(u.outbound).remaining_minutes) == (7, 7)
    with sessions() as s:
        c = _client(s, inbound_minutes=10, outbound_minutes=10)
        u = quota.usage(s, c)
        assert u.minutes is None and not u.unified_minutes
        assert u.inbound.pool_used_seconds is None


def test_running_calls_count_elapsed_time(sessions):
    with sessions() as s:
        c = _client(s, inbound_minutes=10)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=240)
        _call(s, c, CallMode.entrante, CallStatus.en_curso, started_ago=120)
        _call(s, c, CallMode.saliente, CallStatus.finalizada, started_ago=100, duration=90)
        remaining = quota.remaining_seconds(s, c, CallMode.entrante)
        assert remaining == 600 - 240 - 180                                 # 120 s y algo: va por el tercer minuto
        assert 600 - 240 - 125 <= quota.remaining_seconds(s, c, CallMode.entrante, running_exact=True) <= 600 - 240 - 120
        assert quota.remaining_seconds(s, c, CallMode.saliente) is None     # sin tope
        assert quota.remaining_seconds(s, c, CallMode.prueba) is None       # no consume minutos


def test_toll_free_inbound_counts_like_any_other(sessions):
    with sessions() as s:
        c = _client(s, inbound_minutes=100, outbound_minutes=100)
        n0800, n0810, geo = (PhoneNumber(client_id=c.id, e164=e) for e in ("+548002201233", "+548105550000",
                                                                             "+543515550000"))
        s.add_all([n0800, n0810, geo])
        s.flush()
        for number in (n0800, n0810, geo):
            _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=60, number=number)
        _call(s, c, CallMode.web, CallStatus.finalizada, started_ago=500, duration=60)
        start, end = quota.month_bounds()
        assert quota.used_seconds(s, c.id, CallMode.entrante, start, end) == 4 * 60
        _call(s, c, CallMode.entrante, CallStatus.en_curso, started_ago=30, number=n0800)
        assert quota.used_seconds(s, c.id, CallMode.entrante, start, end) == 5 * 60


def test_each_call_counts_by_started_minute(sessions):
    with sessions() as s:
        c = _client(s, inbound_minutes=10, outbound_minutes=10)
        for seconds in (1, 12, 60, 61):                # 1 + 1 + 1 + 2 min; la de 0 s no se atendio
            _call(s, c, CallMode.saliente, CallStatus.finalizada, started_ago=500, duration=seconds)
        _call(s, c, CallMode.saliente, CallStatus.fallida, started_ago=500, duration=0)
        start, end = quota.month_bounds()
        assert quota.used_seconds(s, c.id, CallMode.saliente, start, end) == 5 * 60
        assert quota.usage(s, c).outbound.used_seconds == 5 * 60


def test_usage_never_shows_fractions(sessions):
    from app.api.routers.clients import _minutes

    with sessions() as s:
        c = _client(s, inbound_minutes=10)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=12)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, started_ago=500, duration=61)
        out = _minutes(quota.usage(s, c).inbound)
        assert (out.used_minutes, out.remaining_minutes) == (3, 7)
        assert isinstance(out.projected_minutes, int)


def test_running_call_keeps_the_minute_it_started(sessions):
    """La ultima llamada usa entero el ultimo minuto: se descuenta al empezar, pero no se corta hasta que termina."""
    with sessions() as s:
        c = _client(s, inbound_minutes=1, outbound_minutes=0)
        _call(s, c, CallMode.entrante, CallStatus.en_curso, started_ago=10)
        assert quota.remaining_seconds(s, c, CallMode.entrante) == 0     # no entra otra
        assert 45 <= quota.remaining_seconds(s, c, CallMode.entrante, running_exact=True) <= 50


def test_stale_active_calls_do_not_block(sessions):
    with sessions() as s:
        c = _client(s, max_concurrent_calls=1)
        # Quedo "en curso" hace horas (se cayo el worker): no ocupa lugar.
        _call(s, c, CallMode.prueba, CallStatus.en_curso, started_ago=7200, created_ago=7200)
        assert quota.active_calls(s, c.id) == 0
        assert quota.admit(s, c.id, CallMode.prueba) is None
        _call(s, c, CallMode.prueba, CallStatus.sonando)
        assert quota.active_calls(s, c.id) == 1


def test_lock_client_returns_the_client_and_rejects_inactive(sessions):
    """El lock de admision (compartido por la voz y el chat web) devuelve el cliente o QuotaExceeded client_inactive."""
    with sessions() as s:
        c = _client(s)
        assert quota.lock_client(s, c.id).id == c.id
        c.active = False
        s.flush()
        with pytest.raises(QuotaExceeded) as e:
            quota.lock_client(s, c.id)
        assert e.value.code == "client_inactive"


def test_period_start_in_billing_timezone():
    # 15-oct 15:45 UTC = 12:45 en Buenos Aires (UTC-3).
    now = naive_utc(2026, 10, 15, 15, 45)
    assert quota.period_start("hour", now) == naive_utc(2026, 10, 15, 15)
    assert quota.period_start("day", now) == naive_utc(2026, 10, 15, 3)
    assert quota.period_start("month", now) == naive_utc(2026, 10, 1, 3)
    # 02:30 UTC todavia es el dia anterior (23:30) en Buenos Aires.
    assert quota.period_start("day", naive_utc(2026, 10, 15, 2, 30)) == naive_utc(2026, 10, 14, 3)


def test_call_count_limits_cut_by_hour_and_day(sessions):
    with sessions() as s:
        c = _client(s, max_calls_per_hour=2, max_calls_per_day=3)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, created_ago=60)
        _call(s, c, CallMode.saliente, CallStatus.fallida, created_ago=120)
        # No cuentan: rechazada por el tier, prueba y loadtest.
        _call(s, c, CallMode.entrante, CallStatus.rechazada, created_ago=30)
        _call(s, c, CallMode.prueba, CallStatus.finalizada, created_ago=30)
        _call(s, c, CallMode.loadtest, CallStatus.finalizada, created_ago=30)
        with pytest.raises(QuotaExceeded) as e:
            quota.admit(s, c.id, CallMode.entrante)
        assert e.value.code == "calls_per_hour"
        # Las de prueba y el loadtest no tienen este tope.
        assert quota.admit(s, c.id, CallMode.prueba) is None


def test_call_count_limit_per_day_ignores_older_days(sessions):
    with sessions() as s:
        c = _client(s, max_calls_per_day=1, max_calls_per_month=2)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, created_ago=3 * 86400)   # hace 3 dias
        # Con la de hace 3 dias no se pasa del dia; si cae en el mes, ya hay 1 de 2.
        _call(s, c, CallMode.saliente, CallStatus.finalizada, created_ago=10)
        with pytest.raises(QuotaExceeded) as e:
            quota.admit(s, c.id, CallMode.saliente)
        assert e.value.code == "calls_per_day"


def test_call_count_limit_per_month_and_unlimited(sessions):
    with sessions() as s:
        c = _client(s, max_calls_per_month=1)
        assert quota.admit(s, c.id, CallMode.entrante) is None
        _call(s, c, CallMode.entrante, CallStatus.finalizada, created_ago=0)
        with pytest.raises(QuotaExceeded) as e:
            quota.admit(s, c.id, CallMode.saliente)
        assert e.value.code == "calls_per_month"
        free = _client(s, "unl")
        for _ in range(3):
            _call(s, free, CallMode.entrante, CallStatus.finalizada)
        assert quota.admit(s, free.id, CallMode.entrante) is None     # NULL = ilimitado


def test_projected_seconds_only_for_the_current_period():
    start, end = naive_utc(2026, 10, 1, 3), naive_utc(2026, 11, 1, 3)       # 31 dias
    # Con el primer cuarto del mes consumido, 600 s, al mismo ritmo son 2400 al final.
    now = start + (end - start) / 4
    assert quota.projected_seconds(600, start, end, now) == pytest.approx(2400)
    assert quota.projected_seconds(0, start, end, now) == 0
    assert quota.projected_seconds(600, start, end, start) is None          # recien empieza: sin ritmo
    assert quota.projected_seconds(600, start, end, end) is None            # un mes pasado
    assert quota.projected_seconds(600, start, end, start - datetime.timedelta(days=1)) is None


def test_usage_reports_call_counts(sessions):
    with sessions() as s:
        c = _client(s, max_calls_per_hour=20)
        _call(s, c, CallMode.entrante, CallStatus.finalizada, created_ago=10)
        _call(s, c, CallMode.prueba, CallStatus.finalizada, created_ago=10)
        u = quota.usage(s, c)
        assert (u.calls_hour.used, u.calls_hour.limit) == (1, 20)
        assert u.calls_day.limit is None and u.calls_month.used == 1


def test_seconds_round_up_like_anura(sessions):
    """Los segundos reales se guardan redondeados hacia arriba, como los cuenta Anura: 60,4 s = 61 s = 2 min."""
    import time

    from app.voice import direct

    assert [quota.elapsed_seconds(x) for x in (0, 0.0, 30, 59.2, 60.0, 60.02, 302.5, -1)] == [0, 0, 30, 60, 60, 61, 303, 0]
    with sessions() as s:
        c = _client(s, inbound_minutes=10)
        _call(s, c, CallMode.entrante, CallStatus.en_curso, started_ago=61)
        conv = s.scalars(select(CallRow.conversation_id)).one()
        s.commit()
    direct._finish_call(sessions, conv, "customer_hangup", time.time() - 60.4)
    with sessions() as s:
        call = s.get(CallRow, conv)
        assert call.duration_seconds == 61
        start, end = quota.month_bounds()
        assert quota.used_seconds(s, c.id, CallMode.entrante, start, end) == 2 * 60
