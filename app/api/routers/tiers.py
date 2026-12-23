from fastapi import APIRouter
from sqlalchemy import func, null, select
from sqlalchemy.exc import IntegrityError

from ...models import Client, Tier
from ...services import limits, phone_numbers
from ...services.errors import Conflict, NotFound
from ..deps import DB, AdminPrincipal
from ..schemas import TierIn, TierOut, TierUpdate

router = APIRouter(prefix="/tiers", tags=["tiers"])


def _out(db, tier: Tier) -> TierOut:
    count = db.scalar(select(func.count()).select_from(Client).where(Client.tier_id == tier.id)) or 0
    return TierOut.model_validate(tier).model_copy(update={"clients_count": count})


def _derived_call_minutes(inbound: int | None, outbound: int | None) -> int | None:
    """El mayor de los dos sentidos, o NULL si alguno es ilimitado (un tier unificado nace acotado como
    el separado que reemplaza)."""
    if inbound is None or outbound is None:
        return None
    return max(inbound, outbound)


def _get(db, tier_id: str) -> Tier:
    tier = db.get(Tier, tier_id)
    if tier is None:
        raise NotFound("Tier inexistente")
    return tier


@router.get("", response_model=list[TierOut])
def list_tiers(_: AdminPrincipal, db: DB):
    return [_out(db, t) for t in db.scalars(select(Tier).order_by(Tier.name))]


@router.post("", response_model=TierOut, status_code=201)
def create_tier(body: TierIn, _: AdminPrincipal, db: DB):
    data = body.model_dump()
    data["campaign_channels"] = list(dict.fromkeys(data["campaign_channels"]))
    if data["unified_minutes"] and data["call_minutes"] is None:
        data["call_minutes"] = _derived_call_minutes(data["inbound_minutes"], data["outbound_minutes"])
    if data["max_wa_qr_accounts"] is None:
        data["max_wa_qr_accounts"] = null()   # sin tope explicito; el default 0 de la columna es para cuando no se envia
    if data["max_knowledge_entries"] is None:
        data["max_knowledge_entries"] = null()   # sin tope explicito; el default 0 de la columna es para cuando no se envia
    tier = Tier(**data)
    db.add(tier)
    try:
        db.commit()
    except IntegrityError:
        raise Conflict(f"Ya existe un tier {body.name!r}") from None
    return _out(db, tier)


@router.get("/{tier_id}", response_model=TierOut)
def get_tier(tier_id: str, _: AdminPrincipal, db: DB):
    return _out(db, _get(db, tier_id))


@router.patch("/{tier_id}", response_model=TierOut)
def update_tier(tier_id: str, body: TierUpdate, _: AdminPrincipal, db: DB):
    """Solo los campos enviados; un limite en null lo deja ilimitado. Aplica desde ya
    al mes en curso."""
    tier = _get(db, tier_id)
    changes = body.model_dump(exclude_unset=True)
    for k, v in changes.items():
        if v is None and k in ("name", "description", "campaign_channels", "campaign_followup", "whatsapp",
                             "external_agent", "code_tools", "white_label", "advanced_reports", "internal",
                             "direct_calls", "unified_minutes"):
            continue    # no son nulables: null = no cambiar
        if k == "campaign_channels":
            v = list(dict.fromkeys(v))
        setattr(tier, k, v)
    if changes.get("unified_minutes") is True and "call_minutes" not in changes and tier.call_minutes is None:
        tier.call_minutes = _derived_call_minutes(tier.inbound_minutes, tier.outbound_minutes)
    if tier.max_phone_numbers is not None:
        for client in db.scalars(select(Client).where(Client.tier_id == tier.id)):
            phone_numbers.check_tier_fits(db, client, tier)
    if "campaign_channels" in changes:      # las campañas de un canal que el plan ya no incluye se pausan
        for client in db.scalars(select(Client).where(Client.tier_id == tier.id)):
            limits.pause_campaigns_outside_plan(db, client, limits.effective_limits(db, client))
    try:
        db.commit()
    except IntegrityError:
        raise Conflict("Ya existe un tier con ese nombre") from None
    return _out(db, tier)


@router.delete("/{tier_id}", status_code=204)
def delete_tier(tier_id: str, _: AdminPrincipal, db: DB):
    tier = _get(db, tier_id)
    if db.scalar(select(func.count()).select_from(Client).where(Client.tier_id == tier.id)):
        raise Conflict("El tier tiene clientes asignados", "tier_in_use")
    db.delete(tier)
    db.commit()
