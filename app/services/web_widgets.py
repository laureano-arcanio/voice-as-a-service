"""Chat web embebible (docs/features/CHAT_WEB.md): el widget de un agente y sus dominios.

- Del cliente: uno activo por agente, con el tope del tier (`max_web_widgets`); se pausa, se
  regenera (revoca y crea otro con la misma config) o se revoca. La apariencia y los dominios
  permitidos (`allowed_origins`) los elige el cliente.
- Publico (T4/T5): `public_view` y `_resolve` leen el widget por `token`; la apertura del chat es el
  `first_message` del agente renderizado para `webchat` (el mismo que usa el motor); la CSP del iframe
  arma `frame-ancestors` solo con valores normalizados y validados aca.
- Los dominios se normalizan (minusculas, solo host, IDN a punycode) y se validan con una regex
  estricta: nada con `;`, espacios o comillas puede terminar en un header CSP. Ademas el dominio
  tiene que ser registrable (Public Suffix List): `com.ar` o `github.io` no son de un sitio, y la
  seccion privada rechaza `*.github.io`. Los valores viejos que no pasan se ignoran al leer.
- Imagen (opcional): la misma codificacion del link para llamar (`app/services/images.py`) en
  CALL_LINK_IMAGES_DIR, con archivos `w-<hex>` que no comparten los links.
"""
import encodings.idna
import ipaddress
import logging
import re
import secrets
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from urllib.parse import urlparse

from publicsuffixlist import PublicSuffixList
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..agents.definitions import DefinitionSource
from ..config import settings
from ..conversation import variables
from ..conversation.models import WEB_CHAT_CHANNEL, ConversationState
from ..db import utcnow
from ..models import Agent, Client, WebWidget
from . import limits as limits_service
from .errors import Conflict, Invalid, NotFound, QuotaExceeded
from .images import encode_square

logger = logging.getLogger(__name__)

TOKEN_BYTES = 9          # 12 caracteres de base64url, 72 bits
# Lo que se puede cambiar de un widget (PATCH).
EDITABLE = ("title", "subtitle", "color", "position", "privacy_url", "paused", "allowed_origins")
# Los datos de la llamada de la apertura del chat (como `_admit` en web_chats.py).
OPENING_CALL = {"mode": WEB_CHAT_CHANNEL, "direction": "inbound"}
POSITIONS = ("right", "left")
MAX_ORIGINS = 20
COLOR_RE = re.compile(r"^#[0-9a-f]{6}$")
DOMAIN_RE = re.compile(r"^(\*\.)?([a-z0-9-]{1,63}\.)+[a-z0-9-]{2,63}$")
LOCALHOST_RE = re.compile(r"^localhost:\d{2,5}$")
SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://")


def enabled() -> bool:
    """El widget necesita Turnstile (las dos claves) para poder validar al visitante."""
    return bool(settings.turnstile_secret_key and settings.turnstile_site_key)


def base_url() -> str:
    if settings.web_chat_base_url:
        return settings.web_chat_base_url.rstrip("/")
    panel = next((o.strip().rstrip("/") for o in settings.app_origins.split(",") if o.strip()), "")
    return f"{panel}/chat"


def script_url() -> str:
    return f"{base_url()}/widget.js"


def page_url(token: str) -> str:
    return f"{base_url()}/w/{token}"


def test_url(token: str) -> str:
    return f"{base_url()}/prueba/{token}"


def snippet(widget: WebWidget) -> str:
    return f'<script src="{script_url()}" data-widget="{widget.token}" async></script>'


def image_url(widget: WebWidget) -> str | None:
    """Por la API publica del chat; `v` cambia con cada imagen."""
    if not widget.image:
        return None
    return f"/api/v1/public/web-widgets/{widget.token}/image?v={Path(widget.image).stem[:8]}"


def new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


# ---------- dominios ----------

@cache
def _psl() -> PublicSuffixList:
    """La lista viene en el paquete (sin red); se actualiza subiendo la version fija de requirements.txt.
    `accept_unknown` y `accept_encoded_idn` ya vienen en True: TLD desconocidos y punycode valen."""
    return PublicSuffixList()


def _public_suffix(value: str) -> bool:
    """True si el valor sin `*.` es un sufijo publico (com.ar, co.uk, github.io): no es el dominio de un sitio."""
    bare = value[2:] if value.startswith("*.") else value
    return _psl().privatesuffix(bare) is None


def _is_ip(host: str) -> bool:
    if re.fullmatch(r"\d+(\.\d+){3}", host):
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def _ascii_host(host: str) -> str | None:
    """IDN a punycode etiqueta por etiqueta; None si no se puede convertir."""
    try:
        return ".".join(encodings.idna.ToASCII(label).decode("ascii") if not label.isascii() else label
                        for label in host.split("."))
    except (UnicodeError, ValueError):
        return None


def _normalize_origin(raw: str) -> str | None:
    value = raw.strip().lower()
    if SCHEME_RE.match(value):
        parsed = urlparse(value)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return None
        value = f"localhost:{parsed.port}" if parsed.hostname == "localhost" and parsed.port else parsed.hostname
    if value.startswith("*."):
        head, rest = "*", value[2:]
    else:
        head, rest = "", value
    ascii_rest = _ascii_host(rest)
    if ascii_rest is None:
        return None
    value = f"{head}.{ascii_rest}" if head else ascii_rest
    if LOCALHOST_RE.fullmatch(value):
        return value
    bare = value[2:] if value.startswith("*.") else value
    if _is_ip(bare) or not DOMAIN_RE.fullmatch(value):
        return None
    return value


def _syntax_message(raw: str) -> str:
    return (f"«{raw[:100]}» no es un dominio: poné solo el dominio, sin https ni ruta "
            "(por ejemplo misitio.com.ar)")


def _public_suffix_message(value: str) -> str:
    return (f"{value[:100]} es un dominio público (como com.ar o github.io), no el de un sitio: "
            "poné el tuyo, por ejemplo misitio.com.ar o *.misitio.com.ar")


def _bare_suffix(raw: str) -> str | None:
    """Un valor sin esquema, ruta ni separadores que es un sufijo publico aunque no pase la regex
    (por ejemplo `*.xn--p1ai` o `com`): se informa como tal y no como error de sintaxis."""
    value = raw.strip().lower()
    if SCHEME_RE.match(value) or any(ch in value for ch in " ;/\t\n\"'`"):
        return None
    head = "*." if value.startswith("*.") else ""
    bare = _ascii_host(value[2:] if head else value)
    if not bare or not re.fullmatch(r"[a-z0-9.-]+", bare) or ".." in bare:
        return None
    return f"{head}{bare}" if _public_suffix(bare) else None


def normalize_origins(values: list[str]) -> list[str]:
    """Minusculas, solo host (y puerto si es localhost), IDN a punycode, sin IPs, hasta 20 y sin repetidos.
    Un valor invalido corta con 422 `invalid_origin` y el path `allowed_origins.<i>`."""
    if len(values) > MAX_ORIGINS:
        raise Invalid("Hasta 20 dominios permitidos", "invalid_origin",
                      [{"path": "allowed_origins", "message": f"Hasta {MAX_ORIGINS} dominios permitidos"}])
    out: list[str] = []
    for i, raw in enumerate(values):
        value = _normalize_origin(str(raw))
        if value is None:
            suffix = _bare_suffix(str(raw))
            if suffix:
                raise Invalid("Es un dominio público", "invalid_origin",
                              [{"path": f"allowed_origins.{i}", "message": _public_suffix_message(suffix)}])
            raise Invalid("Dominio no válido", "invalid_origin",
                          [{"path": f"allowed_origins.{i}", "message": _syntax_message(str(raw).strip())}])
        if not LOCALHOST_RE.fullmatch(value) and _public_suffix(value):
            raise Invalid("Es un dominio público", "invalid_origin",
                          [{"path": f"allowed_origins.{i}", "message": _public_suffix_message(value)}])
        if value not in out:
            out.append(value)
    return out


def usable_origins(patterns: list[str] | tuple[str, ...]) -> list[str]:
    """Los dominios guardados que siguen siendo validos: normalizados (iguales a lo guardado), sin IPs,
    sin sufijos publicos; `localhost:<puerto>` no pasa por la PSL. Un valor viejo invalido se ignora."""
    out: list[str] = []
    for pattern in patterns or ():
        value = _normalize_origin(str(pattern))
        if value is None or value != str(pattern):
            continue
        if not LOCALHOST_RE.fullmatch(value) and _public_suffix(value):
            continue
        out.append(value)
    return out


def host_matches(host: str, patterns: list[str] | tuple[str, ...]) -> bool:
    """El host es uno permitido: exacto, o subdominio de `*.x` (el dominio pelado no matchea `*.x`)."""
    host = (host or "").strip().lower().rstrip(".")
    for p in usable_origins(patterns):
        if p.startswith("*."):
            base = p[2:]
            if host != base and host.endswith(f".{base}"):
                return True
        elif host == p:
            return True
    return False


def frame_ancestors(patterns: list[str] | tuple[str, ...]) -> str:
    """Las fuentes de `frame-ancestors` para la CSP (solo valores ya guardados y re-validados)."""
    out = []
    for p in usable_origins(patterns):
        if LOCALHOST_RE.fullmatch(p):
            out.extend((f"http://{p}", f"https://{p}"))
        else:
            out.append(f"https://{p}")
    return " ".join(out)


# ---------- validaciones ----------

def _check_color(value: str | None) -> str:
    color = (value or "").strip().lower()
    if color and not COLOR_RE.fullmatch(color):
        raise Invalid("El color tiene que ser #rrggbb", "invalid_color",
                      [{"path": "color", "message": "El color tiene que ser #rrggbb"}])
    return color


def _check_privacy_url(value: str | None) -> str:
    url = (value or "").strip()
    if url and (len(url) > 500 or not url.startswith(("http://", "https://"))):
        raise Invalid("La privacidad tiene que ser una URL http(s)", "invalid_privacy_url",
                      [{"path": "privacy_url", "message": "Tiene que ser una URL http(s) de hasta 500 caracteres"}])
    return url


def _check_position(value: str | None) -> str:
    position = (value or "").strip().lower()
    if position not in POSITIONS:
        raise Invalid("La posición tiene que ser right o left", "invalid_position",
                      [{"path": "position", "message": "right o left"}])
    return position


# ---------- del cliente ----------

def for_agent(s: Session, agent_id: str) -> WebWidget | None:
    return s.scalar(select(WebWidget).where(WebWidget.agent_id == agent_id, WebWidget.revoked_at.is_(None)))


def active_agent_ids(s: Session, agent_ids: list[str]) -> set[str]:
    """Agentes con un chat web activo (para la columna Publicado en de la lista de agentes)."""
    if not agent_ids:
        return set()
    return set(s.scalars(select(WebWidget.agent_id).where(
        WebWidget.agent_id.in_(agent_ids), WebWidget.revoked_at.is_(None))))


def active_count(s: Session, client_id: str) -> int:
    return s.scalar(select(func.count()).select_from(WebWidget).where(
        WebWidget.client_id == client_id, WebWidget.revoked_at.is_(None))) or 0


def _values(fields: dict) -> dict:
    values = {k: v for k, v in fields.items() if k in EDITABLE and v is not None}
    if "allowed_origins" in values:
        values["allowed_origins"] = normalize_origins(values["allowed_origins"] or [])
    for key in ("title", "subtitle"):
        if key in values:
            values[key] = (values[key] or "").strip()
    if "color" in values:
        values["color"] = _check_color(values["color"])
    if "privacy_url" in values:
        values["privacy_url"] = _check_privacy_url(values["privacy_url"])
    if "position" in values:
        values["position"] = _check_position(values["position"])
    return values


def create(s: Session, agent: Agent, user_id: str | None, **fields) -> WebWidget:
    if agent.archived_at is not None:
        raise Conflict("El agente está archivado")
    if for_agent(s, agent.id) is not None:
        raise Conflict("El agente ya tiene un chat web", "web_widget_exists")
    client = s.get(Client, agent.client_id)
    cap = limits_service.effective_limits(s, client).max_web_widgets
    if cap is not None and active_count(s, client.id) >= cap:
        if cap == 0:
            raise QuotaExceeded("Tu plan no incluye el chat web", "web_chat_not_in_plan")
        raise QuotaExceeded(f"Tu plan incluye {cap} widget{'s' if cap != 1 else ''} de chat web",
                            "web_widgets_limit")
    values = _values(fields)
    widget = WebWidget(client_id=agent.client_id, agent_id=agent.id, token=new_token(), created_by=user_id, **values)
    s.add(widget)
    s.flush()
    return widget


def update(s: Session, widget: WebWidget, fields: dict) -> WebWidget:
    """`fields`: solo lo que vino en el pedido."""
    values = _values(fields)
    for key, value in values.items():
        setattr(widget, key, value)
    s.flush()
    return widget


def rotate(s: Session, widget: WebWidget, user_id: str | None) -> WebWidget:
    """Revoca el widget y crea otro con la misma config e imagen: el token viejo deja de andar (404)."""
    widget.revoked_at = utcnow()
    s.flush()
    new = WebWidget(client_id=widget.client_id, agent_id=widget.agent_id, token=new_token(), created_by=user_id,
                    image=widget.image, **{k: getattr(widget, k) for k in EDITABLE})
    s.add(new)
    s.flush()
    return new


def revoke(s: Session, widget: WebWidget) -> None:
    widget.revoked_at = utcnow()
    s.flush()
    _drop_image(s, widget.image)


# ---------- imagen ----------

def image_path(widget: WebWidget) -> Path | None:
    if not widget.image:
        return None
    path = settings.call_link_images_dir / widget.image
    return path if path.is_file() else None


def _drop_image(s: Session, name: str | None) -> None:
    """Borra el archivo si ningun widget activo lo usa (regenerar comparte la imagen)."""
    if not name:
        return
    in_use = s.scalar(select(func.count()).select_from(WebWidget).where(
        WebWidget.image == name, WebWidget.revoked_at.is_(None))) or 0
    if not in_use:
        (settings.call_link_images_dir / name).unlink(missing_ok=True)


def set_image(s: Session, widget: WebWidget, data: bytes) -> WebWidget:
    content, ext = encode_square(data)
    name = f"w-{secrets.token_hex(16)}{ext}"
    settings.call_link_images_dir.mkdir(parents=True, exist_ok=True)
    (settings.call_link_images_dir / name).write_bytes(content)
    old, widget.image = widget.image, name
    s.flush()
    _drop_image(s, old)
    return widget


def remove_image(s: Session, widget: WebWidget) -> WebWidget:
    old, widget.image = widget.image, None
    s.flush()
    _drop_image(s, old)
    return widget


# ---------- publico ----------

def opening(s: Session, agent: Agent, definitions: DefinitionSource) -> str:
    """El primer mensaje del agente renderizado para `webchat`, como lo arma `new_conversation`: el mismo
    texto que se guarda como apertura. Sin `first_message` (o con la definicion rota) queda vacio."""
    try:
        workflow = definitions.get(agent.id, agent.version, s)
    except KeyError:
        logger.warning("chat web: falta la version %s del agente %s", agent.version, agent.id)
        return ""
    if not workflow.first_message.strip():
        return ""
    try:
        state = ConversationState(conversation_id="", agent_id=agent.id, agent_version=agent.version,
                                  channel=WEB_CHAT_CHANNEL,
                                  fields={name: None for name in workflow.analysis_fields})
        variables.start(state, workflow, None, OPENING_CALL)
        return variables.render(workflow.first_message, state, workflow)
    except ValueError:
        logger.warning("chat web: definicion invalida del agente %s", agent.id)
        return ""


@dataclass
class PublicView:
    token: str
    title: str
    subtitle: str
    image_url: str | None
    color: str
    position: str
    opening: str
    privacy_url: str
    allowed_origins: list[str]
    available: bool


def _resolve(s: Session, token: str) -> tuple[WebWidget, Agent, Client]:
    widget = s.scalar(select(WebWidget).where(WebWidget.token == token, WebWidget.revoked_at.is_(None)))
    agent = s.get(Agent, widget.agent_id) if widget else None
    client = s.get(Client, widget.client_id) if widget else None
    if widget is None or agent is None or client is None or agent.archived_at is not None:
        raise NotFound("Este chat ya no está activo.", "widget_not_found")
    return widget, agent, client


def public_view(s: Session, token: str, definitions: DefinitionSource) -> PublicView:
    widget, agent, client = _resolve(s, token)
    definition = agent.definition or {}
    lim = limits_service.effective_limits(s, client)
    return PublicView(
        token=widget.token,
        title=widget.title or (definition.get("agent") or {}).get("name") or agent.name,
        subtitle=widget.subtitle,
        image_url=image_url(widget),
        color=widget.color,
        position=widget.position,
        opening=opening(s, agent, definitions),
        privacy_url=widget.privacy_url,
        allowed_origins=usable_origins(widget.allowed_origins or []),
        available=enabled() and client.active and not widget.paused and lim.max_web_widgets != 0,
    )


def public_image(s: Session, token: str) -> Path:
    widget, _, _ = _resolve(s, token)
    path = image_path(widget)
    if path is None:
        raise NotFound("El chat no tiene imagen", "image_not_found")
    return path
