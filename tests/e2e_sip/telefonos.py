"""Teléfonos IP registrados en Asterisk (`make e2e-sip`, docs/TELEFONIA_ANURA.md).

Contra el Asterisk del e2e (los templates de producción) y un teléfono IP falso (`tests/e2e_sip/fake-telefono`,
un Asterisk registrado por TLS/SRTP con la cuenta que escribe `phones-seed`). Casos:

1. Registrado: la derivación desde LiveKit (`sip_call_to=tel…`) atiende y el teléfono marca 1; audio del
   teléfono hacia el agente.
2. Sin registrar: 480 al instante (menos de 1 s), sin timbrar.
3. Ocupado: una segunda derivación al mismo teléfono da 486.
4. El teléfono no puede marcar: un INVITE suyo a un número argentino se corta (403, cause 21) y no llega al
   Anura falso.
5. `sip_call_to` inválido ("anura", "livekit", "tel", mayúsculas, hex inválido): rechazado; y un REGISTER sin
   clave a otro endpoint no agrega contactos (`anura` 403; `livekit` pide su clave).
6. La recarga de PJSIP (cuenta nueva) con una llamada conectada no la corta: el teléfono sigue y manda 2.
7. `phones/status` pasa a offline cuando el teléfono se desregistra.
"""
import asyncio
import hashlib
import os
import socket
import ssl
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, "/e2e")
import smoke

from google.protobuf.duration_pb2 import Duration
from livekit import api

TEL_REG = "tel000000000001"     # registrado por el teléfono falso
TEL_OFF = "tel000000000002"     # en el archivo de cuentas, sin registrar
TEL_RELOAD = "tel000000000003"  # se agrega durante una llamada para forzar la recarga
SPOOL = Path(os.environ.get("SPOOL", "/spool"))
PHONES = SPOOL / "phones"
PHONE_AMI = ("127.0.0.1", 5039)
ANURA_AMI = ("200.13.42.10", 5038)


# --- AMI (solo el e2e) -------------------------------------------------------

def parse_frame(raw: str) -> dict[str, str]:
    data = {}
    for line in raw.split("\r\n"):
        if ": " in line:
            key, value = line.split(": ", 1)
            data.setdefault(key, value)
    return data


class AMI:
    def __init__(self, host: str, port: int):
        self.host, self.port = host, port
        self.reader = self.writer = None

    async def __aenter__(self):
        self.reader, self.writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), 10)
        await asyncio.wait_for(self.reader.readuntil(b"\r\n"), 5)   # banner
        resp, _ = await self.action(Action="Login", Username="e2e", Secret="e2e-ami")
        if resp.get("Response") != "Success":
            raise RuntimeError(f"AMI {self.host}: {resp}")
        return self

    async def __aexit__(self, *exc):
        self.writer.close()

    async def _frame(self) -> str:
        return (await asyncio.wait_for(self.reader.readuntil(b"\r\n\r\n"), 10)).decode(errors="replace")

    async def action(self, **fields) -> tuple[dict[str, str], str]:
        aid = uuid.uuid4().hex
        fields["ActionID"] = aid
        self.writer.write(("".join(f"{k}: {v}\r\n" for k, v in fields.items()) + "\r\n").encode())
        await self.writer.drain()
        while True:
            raw = await self._frame()
            data = parse_frame(raw)
            if data.get("ActionID") == aid:
                return data, raw

    async def event(self) -> dict[str, str]:
        return parse_frame(await self._frame())

    async def command(self, cmd: str) -> list[str]:
        _, raw = await self.action(Action="Command", Command=cmd)
        return [line for line in raw.split("\r\n")
                if line and not line.startswith(("Response:", "Privilege:", "ActionID:", "--END"))]


async def hangup_cause(ami: AMI, uniqueid: str | None, timeout: float = 10) -> str | None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        event = await ami.event()
        if event.get("Event") == "Hangup" and (not uniqueid or event.get("Uniqueid") == uniqueid):
            return event.get("Cause")
    return None


def channels(lines: list[str]) -> list[str]:
    return [line for line in lines if "!" in line]


# --- estado (Asterisk -> app) ------------------------------------------------

def states() -> dict[str, str]:
    try:
        lines = (PHONES / "status").read_text().splitlines()
    except OSError:
        return {}
    out = {}
    for line in lines:
        parts = line.split()
        if len(parts) == 2:
            out[parts[0]] = parts[1]
    return out


async def wait_state(user: str, want: str, seconds: float, since: float | None = None) -> bool:
    """`since`: el estado tiene que haberse escrito después de ese instante (una recarga de Asterisk deja
    el archivo viejo hasta el próximo tick del bucle)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            fresh = since is None or (PHONES / "status").stat().st_mtime >= since
        except OSError:
            fresh = False
        if fresh and states().get(user) == want:
            return True
        await asyncio.sleep(0.5)
    return False


def add_account(user: str) -> None:
    md5 = hashlib.md5(f"{user}:atentina:e2e-phone-pass".encode()).hexdigest()
    with (PHONES / "accounts").open("a") as f:
        f.write(f"{user} {md5}\n")


# --- REGISTER crudo contra el transporte de los telefonos (registrar) ---------

def register_status(user: str) -> int:
    """Codigo SIP de un REGISTER sin credenciales por TLS 1.2. Un 2xx para un endpoint que no es un telefono
    agregaria un contacto ajeno (Anura, LiveKit): el registrar solo tiene que aceptar las cuentas de telefono."""
    uri, branch = "sip:127.0.0.1:5062", f"z9hG4bK{uuid.uuid4().hex[:16]}"
    msg = (f"REGISTER {uri} SIP/2.0\r\n"
           f"Via: SIP/2.0/TLS 127.0.0.1:5099;branch={branch};rport\r\n"
           f"From: <sip:{user}@127.0.0.1>;tag=probe\r\n"
           f"To: <sip:{user}@127.0.0.1>\r\n"
           f"Call-ID: {branch}@127.0.0.1\r\n"
           f"CSeq: 1 REGISTER\r\n"
           f"Contact: <sip:{user}@127.0.0.1:5099;transport=tls>\r\n"
           "Max-Forwards: 70\r\nExpires: 30\r\nContent-Length: 0\r\n\r\n")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection(("127.0.0.1", 5062), timeout=10) as raw:
        with ctx.wrap_socket(raw, server_hostname="sip.atentina.com.ar") as s:
            s.sendall(msg.encode())
            data = b""
            while b"\r\n\r\n" not in data:
                data += s.recv(4096)
    return int(data.split(b"\r\n", 1)[0].split()[1])


async def registros() -> None:
    anura = await asyncio.to_thread(register_status, "anura")
    livekit = await asyncio.to_thread(register_status, "livekit")
    smoke.check("REGISTER anura rechazado", 300 <= anura < 500, f"SIP {anura}")
    smoke.check("REGISTER livekit pide clave", livekit in (401, 403), f"SIP {livekit}")


# --- casos -------------------------------------------------------------------

async def registrado_y_ocupado(lk, trunk_id) -> None:
    r = smoke.Room("e2e-telefonos-registrado")
    await r.join()
    try:
        first = asyncio.create_task(smoke.dial(lk, trunk_id, r.name, TEL_REG, "destino", ring=10))
        await asyncio.sleep(0.7)   # que el primer INVITE este en curso o conectado
        second = await smoke.dial(lk, trunk_id, r.name, TEL_REG, "destino2", ring=5)
        result, status, secs = await first
        await asyncio.sleep(6)
        digits = r.dtmf.get("destino", [])
        smoke.check("telefono registrado atiende y marca 1", result == "answered" and digits[:1] == ["1"]
                    and r.audio_peak.get("destino", 0) > 500,
                    f"{result} (SIP {status}) en {secs:.1f} s, DTMF {digits}, audio {r.audio_peak.get('destino', 0)}")
        smoke.check("telefono ocupado", second[:2] == ("failed", 486), f"segunda derivacion: {second}")
    finally:
        await r.close(lk)


async def sin_registrar(lk, trunk_id) -> None:
    result, status, secs = await smoke.dial(lk, trunk_id, "e2e-telefonos-sin-registro", TEL_OFF, "destino", ring=5)
    smoke.check("sin registrar da 480 al instante", (result, status) == ("failed", 480) and secs < 1.0,
                f"{result} (SIP {status}) en {secs:.2f} s")


async def rechazados(lk, trunk_id) -> None:
    # "tel" lo corta livekit-sip (484, dirección incompleta) antes de Asterisk; el resto lo decide el dialplan.
    for dest, codes in (("anura", (404,)), ("livekit", (404,)), ("tel", (404, 484)),
                        ("tel0123456789AB", (403,)), ("tel0123456789zz", (403,))):
        result, status, secs = await smoke.dial(lk, trunk_id, f"e2e-telefonos-rechazo-{dest}", dest, "destino", ring=3)
        smoke.check(f"sip_call_to {dest} rechazado", result == "failed" and status in codes,
                    f"{result} (SIP {status}) en {secs:.2f} s")


async def fraude() -> None:
    async with AMI(*PHONE_AMI) as phone, AMI(*ANURA_AMI) as anura:
        before = channels(await anura.command("core show channels concise"))
        resp, _ = await phone.action(Action="Originate", Channel="PJSIP/3510000001@atentina",
                                     Context="from-ami", Exten="s", Priority="1",
                                     CallerID=TEL_REG, Async="true")
        cause = await hangup_cause(phone, resp.get("Uniqueid"))
        await asyncio.sleep(1)
        after = channels(await anura.command("core show channels concise"))
        smoke.check("el telefono no puede marcar", resp.get("Response") == "Success" and cause == "21"
                    and not before and not after,
                    f"Originate {resp.get('Response')}, cause {cause}; canales en el Anura falso "
                    f"{len(before)} -> {len(after)}")


async def recarga(lk, trunk_id) -> None:
    r = smoke.Room("e2e-telefonos-recarga")
    await r.join()
    try:
        result, status, _ = await smoke.dial(lk, trunk_id, r.name, TEL_REG, "destino", ring=10)
        answered = time.monotonic()
        add_account(TEL_RELOAD)
        reloaded = False
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            probe, probe_status, _ = await smoke.dial(lk, trunk_id, "e2e-telefonos-sonda", TEL_RELOAD, "destino", ring=2)
            if (probe, probe_status) == ("failed", 480):   # el endpoint nuevo ya existe: la recarga paso
                reloaded = True
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(max(0.0, 10 - (time.monotonic() - answered)))
        digits = r.dtmf.get("destino", [])
        smoke.check("la recarga no corta la llamada conectada",
                    result == "answered" and reloaded and "2" in digits and "destino" not in r.left,
                    f"recarga {'si' if reloaded else 'no'} con la llamada conectada, DTMF {digits}, "
                    f"audio {r.audio_peak.get('destino', 0)}, corto: {'si' if 'destino' in r.left else 'no'}")
    finally:
        await r.close(lk)


async def offline() -> None:
    online = await wait_state(TEL_REG, "online", 5)
    async with AMI(*PHONE_AMI) as phone:
        await phone.command("pjsip send unregister atentina-reg")
    offline = await wait_state(TEL_REG, "offline", 40)
    smoke.check("status pasa a offline al bajar el telefono", online and offline,
                f"antes {'online' if online else 'sin datos'}, despues {'offline' if offline else 'sin cambio'}: "
                f"{states()}")


async def main() -> int:
    lk = api.LiveKitAPI(os.environ["LIVEKIT_URL"].replace("ws", "http", 1),
                        os.environ["LIVEKIT_API_KEY"], os.environ["LIVEKIT_API_SECRET"])
    await smoke.wait_ready(lk)
    trunk_id = await smoke.trunk(lk)
    await asyncio.sleep(3)
    since = time.time()
    if not await wait_state(TEL_REG, "online", 90, since=since):
        smoke.check("el telefono falso registra", False, f"status: {states()}")
        await lk.aclose()
        return 1
    await registrado_y_ocupado(lk, trunk_id)
    await sin_registrar(lk, trunk_id)
    await rechazados(lk, trunk_id)
    await registros()
    await fraude()
    await recarga(lk, trunk_id)
    await offline()
    await lk.aclose()

    failed = [n for n, ok, _ in smoke.RESULTS if not ok]
    print(f"\n{len(smoke.RESULTS) - len(failed)}/{len(smoke.RESULTS)} casos OK"
          + (f"; fallaron: {', '.join(failed)}" if failed else ""), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    code = asyncio.run(main())
    sys.stdout.flush()
    os._exit(code)   # igual que smoke.py, transfer.py y direct.py: el SDK a veces aborta al liberar la room
