"""Tareas de administracion por linea de comandos.

    python -m app.cli seed                       # idempotente; lo corre `make migrate`
    python -m app.cli create-admin EMAIL         # pide la clave
    python -m app.cli create-api-key CLIENTE_SLUG NOMBRE
    python -m app.cli wa-account PHONE_NUMBER_ID --waba WABA --display "+1 555 145 6632" \
        --client atentina --agent SLUG [--name ...]   # conecta un numero de WhatsApp (idempotente)
    python -m app.cli agents-reference [--slug SLUG] [--apply]  # pasa a los agentes de Atentina la version reescrita de la referencia
    python -m app.cli knowledge-reindex                  # fuerza el recalculo de embeddings (la app lo hace sola)

seed deja lo minimo para operar despues de migrar (todo idempotente: solo crea lo que falta):
- tier "Interno" (sin limites) y cliente "atentina" (nosotros): loadtest, pruebas, la demo de la
  landing y el numero y el WhatsApp propios;
- sus agentes de SEED_AGENTS (el comercial y el del test de capacidad) y uno por agente de
  referencia landing_* (slug sin el prefijo), los que atiende la demo (/api/v1/demo, DEMO_AGENTS).
  Salen de app/agents/reference/; los demas de ahi (eval, tests) no se siembran;
- el numero de Anura (ANURA_DID), atendido por el agente WORKFLOW_ID (demo_booking si no esta);
- el admin ADMIN_EMAIL / ADMIN_PASSWORD si no existe;
- en el catalogo de inferencia, el modelo de chat del .env si no hay modelos de chat y, con
  EMBEDDINGS_API_KEY, el default de embeddings (atentina-embeddings-v1, EMBEDDINGS_MODEL).
"""
import argparse
import difflib
import getpass
import json
import os
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .agents.templates import load_reference, reference_data, reference_ids
from .config import settings
from .db import get_sessionmaker, utcnow
from .llm.catalog import DEFAULT_EMBEDDING_SLUG, DEFAULT_SLUG
from .llm.spec import OPENROUTER_URL, env_spec
from .models import (
    Agent,
    ApiKey,
    Client,
    InferenceModel,
    InferenceServer,
    PhoneNumber,
    Role,
    Tier,
    User,
)
from .services import agents as agent_service
from .services.security import generate_api_key, hash_password

INTERNAL_TIER = "Interno"
INTERNAL_CLIENT = "atentina"
# Agentes de Atentina que el seed crea si faltan: el comercial (numero y WhatsApp propios) y el
# del test de capacidad (scripts/capacity/perfiles/_comun.yml, comparable con CAP-001).
SEED_AGENTS = ("atentina_comercial", "demo_booking")
DEMO_PREFIX = "landing_"


def _log(msg: str) -> None:
    print(msg, flush=True)


def _client(s: Session, slug: str) -> Client:
    """El cliente `slug` en el tier Interno; los crea si faltan."""
    client = s.scalar(select(Client).where(Client.slug == slug))
    if client is not None:
        return client
    tier = s.scalar(select(Tier).where(Tier.name == INTERNAL_TIER))
    if tier is None:
        tier = Tier(name=INTERNAL_TIER, description="Sin limites: Atentina (nosotros)",
                    campaign_channels=["whatsapp", "voice"], campaign_followup=True, external_agent=True,
                    code_tools=True, white_label=True, advanced_reports=True, internal=True,
                    direct_calls=True)
        s.add(tier)
        s.flush()
        _log(f"tier {INTERNAL_TIER} creado")
    client = Client(name="Atentina" if slug == INTERNAL_CLIENT else slug.capitalize(), slug=slug, tier_id=tier.id)
    s.add(client)
    s.flush()
    _log(f"cliente {slug} creado")
    return client


def _ensure_agents(s: Session, client: Client, agents: dict[str, str]) -> None:
    """agents: slug -> agente de referencia. Crea los que faltan."""
    existing = set(s.scalars(select(Agent.slug).where(Agent.client_id == client.id)))
    for slug, rid in agents.items():
        if slug in existing:
            continue
        w = load_reference(rid)
        agent_service.create_agent(s, client, name=slug.capitalize() if rid != slug else slug, slug=slug,
                                   description=w.agent.name, definition=reference_data(rid),
                                   template_id=None, user_id=None)
        _log(f"agente {slug} de {client.slug} creado")
    s.flush()


def seed_inference(s: Session) -> None:
    """Catalogo de inferencia: si no hay modelos de chat, el servidor y el modelo del .env como default
    (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina"). Idempotente."""
    if s.scalar(select(InferenceModel.id).where(InferenceModel.task == "chat").limit(1)) is not None:
        return
    spec = env_spec()
    server = InferenceServer(name="vLLM propio", kind="openai_compatible", base_url=spec.server.base_url,
                             api_key_enc=None, last4="", affinity=spec.dialect.affinity,
                             retries=spec.dialect.retries, timeout=spec.server.timeout, enabled=True)
    s.add(server)
    s.flush()
    s.add(InferenceModel(
        slug=DEFAULT_SLUG, label=spec.label, description="El modelo del .env (VLLM_LLM_MODEL)",
        server_id=server.id, model=spec.model, task="chat", provider=spec.provider,
        reasoning=spec.dialect.reasoning, params=sorted(spec.dialect.params), defaults=spec.defaults,
        thinking_defaults=spec.thinking_defaults, is_default=True, enabled=True))
    _log("catalogo de inferencia: modelo default del .env creado")


def seed_embeddings(s: Session) -> None:
    """Modelo default de embeddings del catalogo: si no hay ninguno y EMBEDDINGS_API_KEY esta, crea el servidor
    (openrouter si la URL es la de OpenRouter; si no, openai_compatible) con la key cifrada y el modelo
    DEFAULT_EMBEDDING_SLUG (`EMBEDDINGS_MODEL`, `EMBEDDINGS_QUERY_PREFIX`). Idempotente. Sin key o sin
    WA_TOKEN_KEY, log y nada (docs/features/LLM_CONEXIONES.md, "Modelos de Atentina")."""
    if s.scalar(select(InferenceModel.id).where(InferenceModel.task == "embedding").limit(1)) is not None:
        return
    if not settings.embeddings_api_key:
        _log("embeddings: sin EMBEDDINGS_API_KEY; no se crea el default de embeddings")
        return
    from .services.errors import ServiceError
    from .services.inference_catalog import check_server_url
    from .whatsapp import crypto
    url = settings.embeddings_url.strip().rstrip("/")
    kind = "openrouter" if url == OPENROUTER_URL else "openai_compatible"
    try:
        base_url = check_server_url(kind, url)
        api_key_enc = crypto.encrypt(settings.embeddings_api_key)
    except crypto.TokenKeyMissing:
        _log("embeddings: falta WA_TOKEN_KEY; no se crea el default de embeddings")
        return
    except ServiceError as e:
        _log(f"embeddings: no se crea el default ({e.message})")
        return
    server = InferenceServer(name="Embeddings", kind=kind, base_url=base_url, api_key_enc=api_key_enc,
                             last4=settings.embeddings_api_key[-4:], enabled=True)
    s.add(server)
    s.flush()
    s.add(InferenceModel(
        slug=DEFAULT_EMBEDDING_SLUG, label="Embeddings",
        description="El modelo de embeddings del .env (EMBEDDINGS_MODEL)", server_id=server.id,
        model=settings.embeddings_model, task="embedding", query_prefix=settings.embeddings_query_prefix,
        is_default=True, enabled=True))
    _log("catalogo de inferencia: modelo default de embeddings creado")


def seed(s: Session) -> None:
    client = _client(s, INTERNAL_CLIENT)
    _ensure_agents(s, client, {rid: rid for rid in SEED_AGENTS})
    seed_inference(s)
    seed_embeddings(s)

    did = os.getenv("ANURA_DID", "").strip()
    if did:
        e164 = f"+54{did}"
        if s.scalar(select(PhoneNumber).where(PhoneNumber.e164 == e164)) is None:
            inbound = s.scalar(select(Agent).where(Agent.client_id == client.id,
                                                   Agent.slug == (os.getenv("WORKFLOW_ID") or "demo_booking")))
            s.add(PhoneNumber(client_id=client.id, e164=e164, label="Anura", assigned_at=utcnow(),
                              agent_id=inbound.id if inbound else None))
            _log(f"numero {e164} asignado a {INTERNAL_CLIENT} ({inbound.slug if inbound else 'sin agente'})")

    seed_demo(s)

    if settings.admin_email and settings.admin_password:
        email = settings.admin_email.lower()
        if s.scalar(select(User).where(User.email == email)) is None:
            s.add(User(email=email, name="Admin", password_hash=hash_password(settings.admin_password),
                       role=Role.admin))
            _log(f"admin {email} creado")
    s.commit()


def seed_demo(s: Session) -> None:
    """Los agentes de la demo de la landing, en DEMO_CLIENT (Atentina)."""
    client = _client(s, settings.demo_client)
    _ensure_agents(s, client, {rid.removeprefix(DEMO_PREFIX): rid for rid in reference_ids()
                               if rid.startswith(DEMO_PREFIX)})


def create_admin(s: Session, email: str, password: str) -> None:
    if len(password) < 10:
        sys.exit("La clave necesita al menos 10 caracteres")
    email = email.lower()
    user = s.scalar(select(User).where(User.email == email))
    if user is not None:
        user.password_hash = hash_password(password)
        _log(f"clave de {email} actualizada")
    else:
        s.add(User(email=email, name="Admin", password_hash=hash_password(password), role=Role.admin))
        _log(f"admin {email} creado")
    s.commit()


def create_api_key(s: Session, client_slug: str, name: str) -> None:
    client = s.scalar(select(Client).where(Client.slug == client_slug))
    if client is None:
        sys.exit(f"cliente inexistente: {client_slug}")
    key, prefix, key_hash = generate_api_key()
    s.add(ApiKey(client_id=client.id, name=name, prefix=prefix, key_hash=key_hash))
    s.commit()
    print(key)


def wa_account(s: Session, phone_number_id: str, waba_id: str, display: str, client_slug: str,
               agent_slug: str, name: str | None) -> None:
    """Crea la cuenta o le actualiza agente, numero visible y nombre. El token queda en
    NULL: se usa WA_ACCESS_TOKEN (system user de nuestro portafolio)."""
    from .services.errors import ServiceError
    from .whatsapp import store as wa_store

    client = s.scalar(select(Client).where(Client.slug == client_slug))
    if client is None:
        sys.exit(f"cliente inexistente: {client_slug}")
    agent = s.scalar(select(Agent).where(Agent.client_id == client.id, Agent.slug == agent_slug))
    if agent is None:
        sys.exit(f"el cliente {client_slug} no tiene el agente {agent_slug}")
    try:
        account = wa_store.account_by_pnid(s, phone_number_id.strip())
        if account is None:
            wa_store.create_account(s, client_id=client.id, agent_id=agent.id, phone_number_id=phone_number_id,
                                    waba_id=waba_id, display_phone_number=display, name=name or "")
            _log(f"cuenta de WhatsApp {phone_number_id} creada ({client_slug}/{agent_slug})")
        else:
            if account.client_id != client.id:
                sys.exit(f"el numero {phone_number_id} ya esta conectado a otro cliente")
            changes = {"agent_id": agent.id, "display_phone_number": display, "waba_id": waba_id}
            if name is not None:
                changes["name"] = name
            wa_store.update_account(s, account, **changes)
            _log(f"cuenta de WhatsApp {phone_number_id} actualizada ({client_slug}/{agent_slug})")
    except ServiceError as e:
        sys.exit(e.message)
    s.commit()


# Lo que la referencia pisa de un agente ya sembrado; el resto de la version vigente (herramientas, derivacion,
# workflows, llm, generation, grabacion, email, voz, audio del primer mensaje) queda como esta.
REFERENCE_KEYS = ("prompt", "first_message", "variables", "analysis")


def _reference_slugs() -> dict[str, str]:
    """slug del agente de atentina -> agente de referencia, los mismos que crea el seed."""
    slugs = {rid: rid for rid in SEED_AGENTS}
    slugs.update({rid.removeprefix(DEMO_PREFIX): rid for rid in reference_ids() if rid.startswith(DEMO_PREFIX)})
    return slugs


def _view(definition: dict) -> list[str]:
    """La definicion en lineas para el diff, con las claves ordenadas (jsonb no guarda el orden) y los textos largos
    en una linea por renglon."""
    out = []
    for key, value in sorted(definition.items()):
        if isinstance(value, str):
            out += [f"{key}:", *(f"    {line}" for line in value.splitlines())]
        else:
            out += json.dumps({key: value}, ensure_ascii=False, indent=2, sort_keys=True).splitlines()
    return out


def reference_merge(current: dict, reference: dict) -> dict:
    """La definicion vigente con el prompt, el primer mensaje, las variables y el analisis de la referencia.
    La voz es la de la base; el audio y la espera del primer mensaje, solo si la referencia los define."""
    merged = {k: v for k, v in current.items() if k not in REFERENCE_KEYS}
    merged["agent"] = {**reference["agent"], **({"voice": v} if (v := current.get("agent", {}).get("voice")) else {})}
    for key in ("first_message_audio", "first_message_delay_ms"):
        if key in reference:
            merged[key] = reference[key]
    for key in REFERENCE_KEYS:
        if key in reference:
            merged[key] = reference[key]
    return merged


def agents_reference(s: Session, apply: bool, slug: str | None = None, client_slug: str = INTERNAL_CLIENT) -> int:
    """Los agentes ya sembrados en `atentina` no toman solos el JSON de app/agents/reference/ (el seed solo crea los
    que faltan). Por cada agente vigente que es una referencia, deja el prompt, el primer mensaje, las variables y el
    analisis de la referencia y conserva el resto de su version vigente. Sin --apply muestra el diff; con --apply
    guarda una version nueva (mismas validaciones que la UI; la vuelta atras es activar la anterior). Idempotente.
    Devuelve cuantos agentes cambian (o cambiaron)."""
    from .services.errors import ServiceError
    client = s.scalar(select(Client).where(Client.slug == client_slug))
    if client is None:
        sys.exit(f"cliente inexistente: {client_slug}")
    mapping = _reference_slugs()
    if slug is not None and slug not in mapping:
        sys.exit(f"{slug} no es un agente de referencia: {', '.join(sorted(mapping))}")
    changed = 0
    agents = s.scalars(select(Agent).where(Agent.client_id == client.id, Agent.archived_at.is_(None),
                                           Agent.slug.in_([slug] if slug else list(mapping))).order_by(Agent.slug))
    for agent in agents:
        reference = reference_data(mapping[agent.slug])
        try:
            current = {k: v for k, v in agent.definition.items() if k != "version"}
            new = agent_service.normalize_definition(reference_merge(current, reference), agent.slug, agent.version)
        except ServiceError as e:
            _log(f"{agent.slug}: no se pudo ({e.message} {e.details})")
            continue
        new = {k: v for k, v in new.items() if k != "version"}
        if new == current:
            _log(f"{agent.slug} (v{agent.version}): ya es igual a la referencia")
            continue
        changed += 1
        if not apply:
            diff = difflib.unified_diff(_view(current), _view(new), f"{agent.slug} v{agent.version}", "referencia",
                                        lineterm="", n=1)
            _log("\n".join(diff))
        for grant in current.get("tools", []):
            if grant["tool"] not in new["prompt"]:
                _log(f"  aviso: {agent.slug} tiene la herramienta {grant['tool']} y el prompt nuevo no la nombra")
        if apply:
            try:
                agent_service.update_definition(s, agent, new, None)
            except ServiceError as e:
                _log(f"{agent.slug}: no se pudo ({e.message} {e.details})")
                changed -= 1
                continue
            _log(f"{agent.slug}: version {agent.version} creada")
    if apply:
        s.commit()
    elif changed:
        _log(f"{changed} agentes con cambios (sin --apply no se guardó nada)")
    return changed


def knowledge_reindex(s: Session) -> None:
    """Fuerza el recálculo de los embeddings pendientes o de otra huella: rondas hasta vaciar (o tres sin avance).
    Imprime cuántos textos reembebió."""
    import asyncio

    from sqlalchemy.orm import sessionmaker

    from .services import knowledge
    sessions = sessionmaker(bind=s.get_bind(), expire_on_commit=False)
    try:
        n = asyncio.run(knowledge.embed_until_done(sessions))
    except Exception:
        _log("no se pudo reindexar (ver los logs)")
        raise
    _log(f"{n} textos reembebidos")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("seed", help="datos minimos (idempotente)")
    p = sub.add_parser("create-admin", help="crea un admin o le cambia la clave")
    p.add_argument("email")
    p = sub.add_parser("create-api-key", help="API key de un cliente (se imprime una sola vez)")
    p.add_argument("client_slug")
    p.add_argument("name")
    p = sub.add_parser("wa-account", help="conecta un numero de WhatsApp a un agente (idempotente)")
    p.add_argument("phone_number_id")
    p.add_argument("--waba", required=True)
    p.add_argument("--display", required=True, help="numero visible, ej. '+1 555 145 6632'")
    p.add_argument("--client", default=INTERNAL_CLIENT, help="slug del cliente")
    p.add_argument("--agent", required=True, help="slug del agente que atiende")
    p.add_argument("--name", default=None)
    p = sub.add_parser("agents-reference", help="pasa a los agentes de atentina la version reescrita de la referencia")
    p.add_argument("--slug", default=None, help="solo ese agente")
    p.add_argument("--apply", action="store_true", help="sin esto solo muestra el diff")
    p = sub.add_parser("knowledge-reindex", help="fuerza el recalculo de embeddings pendientes o de otra huella (la app lo hace sola); idempotente")
    args = parser.parse_args(argv)
    with get_sessionmaker()() as s:
        if args.cmd == "seed":
            seed(s)
        elif args.cmd == "create-admin":
            password = os.getenv("ADMIN_PASSWORD") or getpass.getpass("Clave: ")
            create_admin(s, args.email, password)
        elif args.cmd == "create-api-key":
            create_api_key(s, args.client_slug, args.name)
        elif args.cmd == "wa-account":
            wa_account(s, args.phone_number_id, args.waba, args.display, args.client, args.agent, args.name)
        elif args.cmd == "agents-reference":
            agents_reference(s, args.apply, args.slug)
        elif args.cmd == "knowledge-reindex":
            knowledge_reindex(s)


if __name__ == "__main__":
    main()
