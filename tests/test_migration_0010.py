"""Migracion 0010 (cantidad de llamadas por hora, dia y mes en los tiers): ida y vuelta en SQLite,
el esquema migrado coincide con los modelos y los tiers que ya existian quedan sin tope."""
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext

from app.db import Base

from .test_migration_0005 import _columns, _run

COLUMNS = {"max_calls_per_hour", "max_calls_per_day", "max_calls_per_month"}
# Agregado despues (0012) que menciona a tiers: el modelo lo tiene y la base en 0010 no.
LATER_TIER_COLUMNS = ("'price_ars'", "'public'", "'sort'", "ck_tiers_price", "'subscriptions'", "'billing_payments'",
                      # 0017 (campañas y agenda).
                      "'campaign_channels'", "'campaign_followup'", "'max_campaigns_per_month'",
                      "'max_campaign_contacts'", "'max_campaign_concurrency'", "'max_contacts'",
                      "ck_tiers_campaign", "ck_tiers_contacts",
                      # 0018 (link para llamar).
                      "'max_call_links'", "ck_tiers_call_links",
                      # 0022 (pedidos a la API de inferencia, con FK a api_keys) y 0023 (equipo).
                      "'api_requests'", "'max_team_members'", "ck_tiers_team_members",
                      # 0025 (WhatsApp por plan) y 0030 (agente externo por plan).
                      "'whatsapp'", "'external_agent'",
                      # 0032 (herramientas del cliente por plan).
                      "'max_tools'", "'code_tools'", "ck_tiers_tools",
                      # 0034 (marca blanca).
                      "'white_label'",
                      # 0036 (reportes).
                      "'advanced_reports'",
                      # 0037 (tier interno).
                      "'internal'",
                      # 0039 (llamadas directas).
                      "'direct_calls'",
                      # 0062 (minutos unificados).
                      "'call_minutes'", "'unified_minutes'",
                      # 0071 (chat web).
                      "'max_web_widgets'", "'web_chat_conversations_month'", "'web_chat_max_concurrent'",
                      "'web_chat_turns_month'", "ck_tiers_web_",
                      # 0076 (WhatsApp por QR) y 0078 (espacio para medios en herramientas).
                      "'max_wa_qr_accounts'", "ck_tiers_wa_qr", "'media_storage_mb'", "ck_tiers_media_storage",
                      # 0079 (base de conocimiento).
                      "'max_knowledge_entries'", "ck_tiers_knowledge_entries")


def test_0010_upgrade_downgrade_upgrade(tmp_path):
    engine = sa.create_engine(f"sqlite:///{tmp_path}/mig.db")
    _run(engine, command.upgrade, "0009")
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO tiers (id, name, description, inbound_minutes, created_at, updated_at) "
                             "VALUES ('pyme', 'Pyme', '', 100, '2026-01-01', '2026-01-01')"))

    _run(engine, command.upgrade, "0010")
    assert COLUMNS <= _columns(engine, "tiers")
    with engine.connect() as conn:
        row = conn.execute(sa.text(
            "SELECT max_calls_per_hour, max_calls_per_day, max_calls_per_month FROM tiers")).one()
        diff = compare_metadata(MigrationContext.configure(conn, opts={"compare_type": True}), Base.metadata)
    assert tuple(row) == (None, None, None)
    assert [d for d in diff if "tiers" in repr(d) and not any(c in repr(d) for c in LATER_TIER_COLUMNS)] == []

    _run(engine, command.downgrade, "0009")
    assert not COLUMNS & _columns(engine, "tiers")
    _run(engine, command.upgrade, "0010")
