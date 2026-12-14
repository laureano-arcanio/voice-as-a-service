"""Teléfonos IP del equipo registrados en nuestro Asterisk (docs/features/TELEFONOS_IP.md).

La cuenta de un teléfono IP es un dato de la persona (`team_members.ip_phone_user` e `ip_phone_md5`). La app escribe
el archivo de datos que lee Asterisk, `<call_recordings_dir>/line-spool/phones/accounts` (`<user> <md5>` por línea,
clientes activos, atómico) al cambiar y en el reconcile del minuto; el bucle del contenedor de Asterisk lo valida,
renderiza `pjsip_telefonos.conf` y escribe `<...>/phones/status` (`<user> online|offline`). Un `status` con más de
`STATUS_MAX_AGE_SECONDS` sin actualizar no es un dato: el teléfono se reporta `unknown`.
"""
import hashlib
import logging
import os
import re
import secrets
import string
import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import Client, TeamMember

logger = logging.getLogger(__name__)

# Realm del auth de PJSIP (contrato con el bucle de Asterisk): md5("<user>:atentina:<clave>").
REALM = "atentina"
PASSWORD_LENGTH = 24
# El bucle de Asterisk reescribe `status` cada 10 s; sin datos recientes, no hay estado.
STATUS_MAX_AGE_SECONDS = 60
# Lo único que puede llegar al archivo de Asterisk y al status.
_USER = re.compile(r"^tel[0-9a-f]{12}$")
_MD5 = re.compile(r"^[0-9a-f]{32}$")
STATUSES = ("online", "offline")


def phones_dir() -> Path:
    return settings.call_recordings_dir / "line-spool" / "phones"


def accounts_path() -> Path:
    return phones_dir() / "accounts"


def status_path() -> Path:
    return phones_dir() / "status"


# ---------- la cuenta de una persona ----------

def new_user() -> str:
    return "tel" + secrets.token_hex(6)


def new_password() -> str:
    """24 caracteres alfanuméricos: se cargan a mano en el teléfono y no dependen del shell."""
    return "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(PASSWORD_LENGTH))


def md5_cred(user: str, password: str) -> str:
    return hashlib.md5(f"{user}:{REALM}:{password}".encode()).hexdigest()


def provision(member: TeamMember) -> str:
    """Crea o regenera la cuenta del teléfono IP. Devuelve la clave: se muestra una vez y no se guarda."""
    if not member.ip_phone_user:
        member.ip_phone_user = new_user()
    password = new_password()
    member.ip_phone_md5 = md5_cred(member.ip_phone_user, password)
    return password


def remove(member: TeamMember) -> None:
    member.ip_phone_user = None
    member.ip_phone_md5 = None


def connection(user: str, password: str) -> dict:
    """Los datos que se cargan en el teléfono, una vez."""
    return {"host": settings.ip_phones_host, "port": settings.ip_phones_port, "transport": "tls",
            "srtp": True, "user": user, "password": password, "codec": "PCMA"}


def member_out(member: TeamMember, statuses: dict[str, str]) -> dict | None:
    """`TeamMemberOut.ip_phone`: sin secretos, solo el usuario y el estado que reporta Asterisk."""
    if not member.ip_phone_user:
        return None
    return {"user": member.ip_phone_user, "status": statuses.get(member.ip_phone_user, "unknown")}


# ---------- archivo de cuentas (app -> Asterisk) ----------

def account_lines(s: Session) -> list[str]:
    """`<user> <md5>` por cuenta válida de un cliente activo, ordenado (un archivo estable no se reescribe)."""
    rows = s.scalars(select(TeamMember).join(Client, Client.id == TeamMember.client_id)
                     .where(Client.active.is_(True), TeamMember.ip_phone_user.is_not(None),
                            TeamMember.ip_phone_md5.is_not(None))
                     .order_by(TeamMember.ip_phone_user))
    return [f"{m.ip_phone_user} {m.ip_phone_md5}\n" for m in rows
            if _USER.fullmatch(m.ip_phone_user or "") and _MD5.fullmatch(m.ip_phone_md5 or "")]


def _write_atomic(path: Path, data: str) -> None:
    # tmp + mv en la misma carpeta, como line_spool.sync_number: Asterisk nunca lee un archivo a medio escribir.
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    tmp.write_text(data)
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)


def sync_accounts(s: Session) -> bool:
    """Deja `accounts` como dice la base. Si el spool no se puede escribir, lo registra: el reconcile reintenta.
    Devuelve si el archivo cambió."""
    data = "".join(account_lines(s))
    path = accounts_path()
    try:
        if path.is_file() and path.read_text() == data:
            return False
        _write_atomic(path, data)
        return True
    except OSError:
        logger.exception("teléfonos IP: no se pudo escribir %s", path)
        return False


def reconcile(s: Session) -> bool:
    """La base manda: escribe las cuentas al arranque, si cambió el equipo y si se perdió el spool."""
    changed = sync_accounts(s)
    if changed:
        logger.info("teléfonos IP: cuentas actualizadas")
    return changed


# ---------- estado (Asterisk -> app) ----------

def read_status(now: float | None = None) -> dict[str, str]:
    """`{user: online|offline}` según Asterisk. Sin archivo o con más de `STATUS_MAX_AGE_SECONDS` sin actualizar,
    vacío: cada teléfono se reporta `unknown`."""
    path = status_path()
    try:
        if (now if now is not None else time.time()) - path.stat().st_mtime > STATUS_MAX_AGE_SECONDS:
            return {}
        lines = path.read_text().splitlines()
    except OSError:
        return {}
    out = {}
    for line in lines:
        parts = line.split()
        if len(parts) == 2 and _USER.fullmatch(parts[0]) and parts[1] in STATUSES:
            out[parts[0]] = parts[1]
    return out
