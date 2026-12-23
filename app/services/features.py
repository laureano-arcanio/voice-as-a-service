"""Que funciones incluye el plan de un cliente, con el motivo de las que no (docs/ARQUITECTURA.md).

La UI bloquea con esto cada pantalla (`GET /plan/features`); el corte de verdad lo hace cada servicio con
los mismos campos del tier (quota, limits.check_*). Sale de los limites efectivos (tier + ajustes), nunca
del nombre del plan: un plan pago sin numeros tampoco hace salientes.
"""
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import Client, PhoneNumber, Tier
from . import limits as limits_service
from .limits import Limits


@dataclass
class Feature:
    enabled: bool
    reason: str | None = None   # lo que hace falta, en lenguaje del cliente


@dataclass
class PlanFeatures:
    client_id: str
    tier_name: str
    free: bool
    features: dict[str, Feature]


def _has_minutes(t: Tier | Limits) -> bool:
    """Si el plan incluye minutos de llamada: la bolsa unificada o los salientes, segun el modo."""
    return (t.call_minutes if t.unified_minutes else t.outbound_minutes) != 0


# Que tier incluye cada funcion: los mismos campos que lee plan_features(), sin los ajustes de un cliente.
TIER_HAS: dict[str, Callable[[Tier], bool]] = {
    "outbound_calls": lambda t: _has_minutes(t) and t.max_phone_numbers != 0,
    "campaigns_voice": lambda t: "voice" in (t.campaign_channels or ()),
    "campaigns_whatsapp": lambda t: "whatsapp" in (t.campaign_channels or ()),
    "whatsapp": lambda t: bool(t.whatsapp),
    "contacts": lambda t: t.max_contacts != 0,
    "team": lambda t: t.max_team_members != 0,
    "call_links": lambda t: t.max_call_links != 0,
    "external_agent": lambda t: bool(t.external_agent),
    "custom_tools": lambda t: t.max_tools != 0,
    "code_tools": lambda t: t.max_tools != 0 and bool(t.code_tools),
    "knowledge": lambda t: t.max_knowledge_entries != 0,
    "white_label": lambda t: bool(t.white_label),
    "advanced_reports": lambda t: bool(t.advanced_reports),
    "direct_calls": lambda t: bool(t.direct_calls),
    "web_chat": lambda t: t.max_web_widgets != 0,
    "whatsapp_qr": lambda t: bool(t.whatsapp) and t.max_wa_qr_accounts != 0,
}


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} y {names[-1]}"


def _where(tiers: list[Tier], key: str) -> str:
    """En que planes esta: "Disponible en los planes Mostrador y Sucursal"."""
    names = [t.name for t in tiers if TIER_HAS[key](t)]
    if not names:
        return "Escribinos y la sumamos a tu plan"
    return f"Disponible en el plan {names[0]}" if len(names) == 1 else f"Disponible en los planes {_names(names)}"


def _upgrade_tiers(s: Session, client: Client) -> list[Tier]:
    """Los planes a los que puede pasar: todos menos el suyo, los gratis y el interno; los que se venden
    por el dashboard primero, por su orden."""
    tiers = s.scalars(select(Tier).where(Tier.id != client.tier_id, Tier.internal.is_(False))).all()
    tiers = [t for t in tiers if t.price_ars != 0]
    return sorted(tiers, key=lambda t: (t.price_ars is None, t.sort, t.price_ars or 0, t.name))


def plan_features(s: Session, client: Client) -> PlanFeatures:
    lim = limits_service.effective_limits(s, client)
    numbers = s.scalar(select(func.count()).select_from(PhoneNumber).where(PhoneNumber.client_id == client.id)) or 0
    enabled = {
        "outbound_calls": _has_minutes(lim) and numbers > 0,
        "campaigns_voice": "voice" in lim.campaign_channels,
        "campaigns_whatsapp": "whatsapp" in lim.campaign_channels,
        "whatsapp": lim.whatsapp,
        "contacts": lim.max_contacts != 0,
        "team": lim.max_team_members != 0,
        "call_links": lim.max_call_links != 0,
        "external_agent": lim.external_agent,
        "custom_tools": lim.max_tools != 0,
        "code_tools": lim.max_tools != 0 and lim.code_tools,
        "knowledge": lim.max_knowledge_entries != 0,
        "white_label": lim.white_label,
        "advanced_reports": lim.advanced_reports,
        "direct_calls": lim.direct_calls,
        "web_chat": lim.max_web_widgets != 0,
        "whatsapp_qr": lim.whatsapp and lim.max_wa_qr_accounts != 0,
    }
    tiers = _upgrade_tiers(s, client) if not all(enabled.values()) else []
    features = {}
    for key, on in enabled.items():
        if on:
            features[key] = Feature(True)
        elif key == "outbound_calls" and _has_minutes(lim):
            features[key] = Feature(False, "Hace falta un número asignado a tu cuenta.")
        elif key == "outbound_calls":
            features[key] = Feature(False, f"{_where(tiers, key)}, con números asignados.")
        elif key == "whatsapp_qr" and not lim.whatsapp:
            features[key] = Feature(False, "Tu plan no incluye WhatsApp.")
        else:
            features[key] = Feature(False, f"{_where(tiers, key)}.")
    return PlanFeatures(client_id=client.id, tier_name=lim.tier_name, free=client.tier.price_ars == 0,
                        features=features)
