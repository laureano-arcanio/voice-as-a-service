"""Claves (argon2), tokens de sesion (JWT HS256) y API keys (SHA-256)."""
import datetime
import hashlib
import hmac
import secrets
from dataclasses import dataclass

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from ..config import settings
from ..models import Role, User

API_KEY_PREFIX = "vaas_"
_hasher = PasswordHasher()
# Hash de referencia para gastar el mismo tiempo cuando el email no existe (no se
# puede distinguir por tiempo un email registrado de uno que no).
_DUMMY_HASH = _hasher.hash("dummy-password-for-timing")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, InvalidHashError):
        return False


@dataclass(frozen=True)
class Principal:
    """Quien hace el pedido: un usuario (sesion) o la API key de un cliente."""
    kind: str               # "user" | "api_key"
    id: str
    role: Role
    client_id: str | None   # None solo para admins
    # De una API key: lo que puede hacer (api_usage.ALL_SCOPES). Un usuario de sesion no se limita por esto.
    scopes: frozenset[str] = frozenset({"calls"})
    # Un usuario por un token OAuth del servidor MCP (services/oauth.py): solo en los pedidos internos del MCP.
    oauth: bool = False
    # Un admin que entró como este cliente desde el panel (header X-Atentina-Client): ve y hace lo del
    # cliente, salvo su cuenta y sus cobros (docs/ARQUITECTURA.md). `id` sigue siendo el del admin.
    support: bool = False
    # Rol del usuario dentro de su cliente (`users.client_role`): admin o user. Nulo cuenta como Usuario.
    # Las API keys, los principales internos (demo, link, campaña) y el admin de la plataforma actúan como Admin.
    client_role: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == Role.admin

    @property
    def client_admin(self) -> bool:
        """Puede lo que solo puede un Admin del cliente (docs/features/EQUIPO_TELEFONIA.md)."""
        return (self.is_admin or self.support or self.kind == "api_key"
                or (self.client_role or "user") == "admin")

    def can_access(self, client_id: str | None) -> bool:
        return self.is_admin or (client_id is not None and client_id == self.client_id)


def create_session_token(user_id: str, role: str, client_id: str | None,
                         session_version: int = 0) -> tuple[str, datetime.datetime]:
    """sv: User.session_version al emitirlo; si despues sube (logout, clave), el token deja de valer."""
    expires = datetime.datetime.now(datetime.UTC) + datetime.timedelta(hours=settings.auth_token_hours)
    payload = {"sub": user_id, "role": role, "cid": client_id, "sv": session_version, "exp": expires,
               "iat": datetime.datetime.now(datetime.UTC)}
    return jwt.encode(payload, settings.auth_secret, algorithm="HS256"), expires


def decode_session_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, settings.auth_secret, algorithms=["HS256"], options={"require": ["sub", "exp"]})
    except jwt.PyJWTError:
        return None


def _setup_key() -> bytes:
    # Clave propia, derivada de la de sesion: un token de alta de clave no vale como sesion
    # (ambos llevan `sub` y `exp`) ni al reves.
    return hashlib.sha256(f"{settings.auth_secret}|password-setup".encode()).digest()


def _fingerprint(password_hash: str) -> str:
    return hashlib.sha256(password_hash.encode()).hexdigest()[:16]


def create_password_setup_token(user_id: str, password_hash: str) -> tuple[str, datetime.datetime]:
    """Link de un solo uso para crear la clave: lleva la huella de la clave actual (`ph`) y deja
    de valer cuando esta cambia, o a las `password_setup_hours`."""
    now = datetime.datetime.now(datetime.UTC)
    expires = now + datetime.timedelta(hours=settings.password_setup_hours)
    payload = {"sub": user_id, "ph": _fingerprint(password_hash), "exp": expires, "iat": now}
    return jwt.encode(payload, _setup_key(), algorithm="HS256"), expires


def decode_password_setup_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, _setup_key(), algorithms=["HS256"], options={"require": ["sub", "exp", "ph"]})
    except jwt.PyJWTError:
        return None


def password_setup_token_matches(payload: dict, password_hash: str) -> bool:
    """False si la clave ya cambio desde que se emitio el token (ya se usó)."""
    return secrets.compare_digest(payload["ph"], _fingerprint(password_hash))


def _handoff_key() -> bytes:
    return hashlib.sha256(f"{settings.auth_secret}|handoff".encode()).digest()


def create_handoff_token(user_id: str, session_version: int, minutes: int = 10) -> str:
    """Link de un solo uso del registro (landing) al dashboard: abre la sesion (POST /auth/handoff).
    Lleva `sv`; al usarlo sube session_version y deja de valer."""
    now = datetime.datetime.now(datetime.UTC)
    payload = {"sub": user_id, "sv": session_version, "iat": now, "exp": now + datetime.timedelta(minutes=minutes)}
    return jwt.encode(payload, _handoff_key(), algorithm="HS256")


def decode_handoff_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, _handoff_key(), algorithms=["HS256"], options={"require": ["sub", "exp", "sv"]})
    except jwt.PyJWTError:
        return None


def _switch_key() -> bytes:
    return hashlib.sha256(f"{settings.auth_secret}|switch".encode()).digest()


def create_switch_token(user_id: str, session_version: int, host: str, seconds: int = 60) -> str:
    """Pase de la sesión a otro host propio (panel <-> telefono., services/session_switch.py): vale para ese
    host (`aud`), una vez (`jti`) y 60 s. No sube session_version: las otras sesiones siguen abiertas."""
    now = datetime.datetime.now(datetime.UTC)
    payload = {"sub": user_id, "sv": session_version, "aud": host, "jti": secrets.token_urlsafe(16), "iat": now,
               "exp": now + datetime.timedelta(seconds=seconds)}
    return jwt.encode(payload, _switch_key(), algorithm="HS256")


def decode_switch_token(token: str, host: str) -> dict | None:
    try:
        return jwt.decode(token, _switch_key(), algorithms=["HS256"], audience=host,
                          options={"require": ["sub", "exp", "sv", "aud", "jti"]})
    except jwt.PyJWTError:
        return None


WIDGET_AUDIENCE = "atentina-widget"
WIDGET_SESSION_HOURS = 2


def _widget_key() -> bytes:
    # Clave propia para la sesión del visitante del chat web: no vale como sesión del panel ni al revés.
    return hashlib.sha256(f"{settings.auth_secret}|web-widget".encode()).digest()


def create_widget_session(conversation_id: str, widget_id: str) -> tuple[str, datetime.datetime]:
    """Sesión del visitante de un chat web: `sub` = conversación, `wid` = widget, 2 h."""
    now = datetime.datetime.now(datetime.UTC)
    expires = now + datetime.timedelta(hours=WIDGET_SESSION_HOURS)
    payload = {"sub": conversation_id, "wid": widget_id, "aud": WIDGET_AUDIENCE, "iat": now, "exp": expires}
    return jwt.encode(payload, _widget_key(), algorithm="HS256"), expires


def decode_widget_session(token: str) -> dict | None:
    try:
        return jwt.decode(token, _widget_key(), algorithms=["HS256"], audience=WIDGET_AUDIENCE,
                          options={"require": ["sub", "wid", "exp", "aud"]})
    except jwt.PyJWTError:
        return None


def _account_code_key() -> bytes:
    return hashlib.sha256(f"{settings.auth_secret}|account-code".encode()).digest()


def _code_mac(user_id: str, purpose: str, code: str) -> str:
    # HMAC con la clave del server: el desafio viaja al navegador y un hash simple del codigo
    # (6 digitos) se adivina en milisegundos.
    return hmac.new(_account_code_key(), f"{user_id}|{purpose}|{code}".encode(), hashlib.sha256).hexdigest()


def new_account_code() -> str:
    return f"{secrets.randbelow(10**6):06d}"


def create_account_code_token(user: User, purpose: str, code: str,
                              new_email: str | None = None) -> tuple[str, datetime.datetime]:
    """Desafio del codigo por mail para cambiar la clave (`password`) o el email (`email`) desde el perfil.
    Lleva el HMAC del codigo, la huella de la clave y el email actuales: deja de valer cuando cualquiera de
    los dos cambia (un solo uso) o a los `account_code_minutes`."""
    now = datetime.datetime.now(datetime.UTC)
    expires = now + datetime.timedelta(minutes=settings.account_code_minutes)
    payload = {"sub": user.id, "pur": purpose, "mac": _code_mac(user.id, purpose, code),
               "ph": _fingerprint(user.password_hash), "em": user.email, "new": new_email,
               "exp": expires, "iat": now}
    return jwt.encode(payload, _account_code_key(), algorithm="HS256"), expires


def check_account_code(token: str, user: User, purpose: str, code: str) -> dict | None:
    """El payload del desafio si vale para este usuario, este proposito y este codigo; None si no."""
    try:
        payload = jwt.decode(token, _account_code_key(), algorithms=["HS256"],
                             options={"require": ["sub", "pur", "mac", "ph", "em", "exp"]})
    except jwt.PyJWTError:
        return None
    ok = (payload["sub"] == user.id and payload["pur"] == purpose and payload["em"] == user.email
          and secrets.compare_digest(payload["ph"], _fingerprint(user.password_hash))
          and secrets.compare_digest(payload["mac"], _code_mac(user.id, purpose, code.strip())))
    return payload if ok else None


def unusable_password_hash() -> str:
    """Hash de una clave al azar que nadie conoce: el usuario existe pero no puede ingresar hasta crear la suya."""
    return hash_password(secrets.token_urlsafe(32))


def generate_api_key() -> tuple[str, str, str]:
    """(clave, prefijo visible, hash)."""
    key = API_KEY_PREFIX + secrets.token_urlsafe(32)
    return key, key[:12], hash_api_key(key)


def hash_api_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()
