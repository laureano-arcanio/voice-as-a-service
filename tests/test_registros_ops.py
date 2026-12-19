"""Operación de Registros sin Docker real: compose, boot.sh, backup.sh, backup-fetch.sh y healthcheck.sh,
copiados a un directorio temporal, con docker, make, curl y gpg falsos en el PATH.
Rol, permisos y restauración reales: make registros-ops-test."""
import gzip
import json
import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
FAKE_DUMP = "-- volcado de prueba " + "x" * 200

# Docker falso: registra cada llamada y responde según lo que pide la prueba por el entorno.
FAKE_DOCKER = f"""#!/bin/bash
echo "docker $*" >> "$FAKE_LOG"
case "$*" in
  *"--profile registros up"*) exit "${{FAKE_REGISTROS_UP_RC:-0}}" ;;
  *"--profile wa-qr-gw up"*) exit "${{FAKE_WA_QR_UP_RC:-0}}" ;;
  *"wg show wg0 latest-handshakes"*) echo "peer ${{FAKE_WG_TS:-0}}" ;;
  *"http://127.0.0.1:8090/health"*) printf '%s' "${{FAKE_WAQR_HEALTH:-}}" ;;
  *"config --services"*) echo app ;;
  "inspect "*) echo running ;;
  *pg_dump*'"$1"'*)
    name="${{@: -1}}"
    [[ " $FAKE_MISSING_DBS " == *" $name "* ]] && {{ echo "no existe $name" >&2; exit 1; }}
    [[ " $FAKE_EMPTY_DBS " == *" $name "* ]] && exit 0
    echo "{FAKE_DUMP} $name" ;;
  *pg_dump*-d\\ crm*) echo "{FAKE_DUMP} crm" ;;
  *pg_dump*) echo "{FAKE_DUMP} principal" ;;
  *"datname = "*) [[ -n "${{FAKE_CRM:-}}" ]] && echo 1 ;;
  *"-tA"*) echo "[]" ;;
esac
exit 0
"""
FAKE_MAKE = '#!/bin/bash\necho "make $*" >> "$FAKE_LOG"\n'
# Devuelve el código de cada URL como lo espera healthcheck.sh; el de Registros, por el entorno.
FAKE_CURL = """#!/bin/bash
echo "curl $*" >> "$FAKE_LOG"
case "$*" in
  *registros*) printf '%s' "$FAKE_REGISTROS_CODE" ;;
  *wa.atentina*) printf 403 ;;
  *) printf 200 ;;
esac
"""
# gpg falso: "descifra" y "cifra" copiando; la huella es fija.
FAKE_GPG = """#!/bin/bash
echo "gpg $*" >> "$FAKE_LOG"
out=""; input=""
while (($#)); do
  case "$1" in
    -o) out="$2"; shift ;;
    -d) input="$2"; shift ;;
    --with-colons) echo "fpr:::::::::ABC123:"; exit 0 ;;
  esac
  shift
done
[[ -n "$out" ]] && { [[ -n "$input" ]] && cp "$input" "$out" || : > "$out"; }
exit 0
"""


class Sandbox:
    def __init__(self, base: Path):
        self.root = base / "repo"
        self.home = base / "home"
        self.bin = base / "bin"
        self.state = base / "state"
        self.backups = base / "backups"
        self.log = base / "calls.log"
        for folder in (self.root, self.home, self.bin, self.state):
            folder.mkdir()
        self.log.touch()
        for name, body in {
            "docker": FAKE_DOCKER,
            "make": FAKE_MAKE,
            "curl": FAKE_CURL,
            "gpg": FAKE_GPG,
            "nvidia-smi": "#!/bin/bash\n",
        }.items():
            path = self.bin / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def copy(self, *relative: str) -> None:
        for rel in relative:
            target = self.root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, target)

    def env_file(self, **values: str) -> None:
        (self.root / ".env").write_text("".join(f"{k}={v}\n" for k, v in values.items()))

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        full_env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "FAKE_LOG": str(self.log),
            "OPS_STATE_DIR": str(self.state),
            "BACKUP_DIR": str(self.backups),
            **env,
        }
        return subprocess.run(
            ["bash", str(self.root / script), *args], env=full_env, capture_output=True, text=True, timeout=60
        )

    def calls(self, prefix: str = "") -> list[str]:
        return [line for line in self.log.read_text().splitlines() if line.startswith(prefix)]


@pytest.fixture
def sandbox(tmp_path):
    return Sandbox(tmp_path)


# --- Compose ---


def _compose_services() -> dict:
    return yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]


def test_registros_tiene_perfil_y_nadie_depende_de_el():
    services = _compose_services()
    assert services["registros"]["profiles"] == ["registros"]
    for name, service in services.items():
        depends = service.get("depends_on") or {}
        assert "registros" not in depends, name


def test_registros_no_recibe_secretos_de_la_plataforma():
    service = _compose_services()["registros"]
    assert "env_file" not in service
    assert all(key.startswith("REGISTROS_") for key in service["environment"])
    assert service["ports"] == ["127.0.0.1:8040:8040"]
    assert service["build"] == "./apps/registros"


def test_env_example_sin_compose_profiles_y_con_las_claves():
    text = (ROOT / ".env.example").read_text()
    assert "COMPOSE_PROFILES" not in text
    documented = {line.lstrip("#").split("=")[0] for line in text.splitlines() if "=" in line}
    assert set(_compose_services()["registros"]["environment"]) - {"REGISTROS_DB_DSN"} <= documented
    assert {"REGISTROS_DB_PASSWORD", "REGISTROS_HEALTH_URL", "BACKUP_EXTRA_DBS"} <= documented
    assert {"BACKUP_R2_ACCOUNT_ID", "BACKUP_R2_BUCKET", "BACKUP_R2_ACCESS_KEY_ID", "BACKUP_R2_SECRET_ACCESS_KEY"} <= documented
    assert "BACKUP_S3_BUCKET" not in text


# --- Compose: gateway de wa-qr, stack del VPS y bucle local ---


def _vps_compose() -> dict:
    return yaml.safe_load((ROOT / "deploy" / "wa-qr-vps" / "docker-compose.yml").read_text())


def _assert_gw_endurecido(service: dict) -> None:
    assert service["read_only"] is True
    assert service["tmpfs"]
    assert service["cap_drop"] == ["ALL"]
    assert set(service["cap_add"]) == {"NET_ADMIN", "SETUID", "SETGID"}
    assert "no-new-privileges:true" in service["security_opt"]
    assert service["sysctls"]["net.ipv4.ip_forward"] == "0"
    assert service["sysctls"]["net.ipv4.conf.all.forwarding"] == "0"
    assert service["mem_limit"] == "64m"
    assert service["pids_limit"] == 64
    assert service["healthcheck"]["test"][-1].endswith("127.0.0.1:8099/health")


def test_wa_qr_gw_tiene_perfil_propio_endurecido_y_sin_dependencias():
    services = _compose_services()
    assert "wa-qr" not in services
    service = services["wa-qr-gw"]
    assert service["profiles"] == ["wa-qr-gw"]
    assert service["build"] == "./deploy/wa-qr-gw"
    assert service["image"] == "waqr-gw"
    for key in ("env_file", "ports", "volumes", "depends_on"):
        assert key not in service
    assert service["environment"]["WA_QR_GW_ROLE"] == "server2"
    assert service["environment"]["WA_QR_GW_PRIVATE_KEY"] == "${WA_QR_WG_PRIVATE_KEY:-}"
    assert service["environment"]["WA_QR_GW_PEER_PUBLIC_KEY"] == "${WA_QR_VPS_WG_PUBLIC_KEY:-}"
    assert service["environment"]["WA_QR_GW_PEER_ENDPOINT"] == "${WA_QR_VPS_ENDPOINT:-}"
    _assert_gw_endurecido(service)
    for name, other in services.items():
        assert "wa-qr-gw" not in (other.get("depends_on") or {}), name


def test_wa_qr_store_key_fuera_de_server2():
    compose = (ROOT / "docker-compose.yml").read_text()
    env_example = (ROOT / ".env.example").read_text()
    assert "WA_QR_STORE_KEY" not in compose
    assert "WA_QR_STORE_KEY" not in env_example
    assert "WA_QR_URL=http://wa-qr-gw:8090" in env_example
    documented = {line.lstrip("#").split("=")[0] for line in env_example.splitlines() if "=" in line}
    assert {"WA_QR_WG_PRIVATE_KEY", "WA_QR_VPS_WG_PUBLIC_KEY", "WA_QR_VPS_ENDPOINT", "WA_QR_VPS_SSH",
            "WA_QR_VPS_SSH_KEY", "WA_QR_DB_PASSWORD", "WA_QR_TOKEN"} <= documented


def test_compose_del_vps_tiene_solo_gw_y_sidecar_sin_base_volumenes_ni_env_file():
    compose = _vps_compose()
    assert compose["name"] == "waqr"
    services = compose["services"]
    assert set(services) == {"gw", "wa-qr"}
    assert "db" not in services
    assert "volumes" not in compose
    for name, service in services.items():
        assert "env_file" not in service, name
        assert "volumes" not in service, name
        assert "depends_on" not in service, name
    gw = services["gw"]
    assert gw["image"] == "waqr-gw"
    assert gw["build"] == "../wa-qr-gw"
    assert gw["ports"] == ["${WA_QR_WG_PORT:-51820}:${WA_QR_WG_PORT:-51820}/udp"]
    assert gw["environment"]["WA_QR_GW_ROLE"] == "vps"
    assert "WA_QR_GW_PEER_ENDPOINT" not in gw["environment"]
    assert "link" in gw["networks"]
    _assert_gw_endurecido(gw)
    sidecar = services["wa-qr"]
    assert sidecar["image"] == "waqr-sidecar"
    assert sidecar["build"] == "../../wa-qr"
    assert "ports" not in sidecar
    env = sidecar["environment"]
    assert env["APP_URL"] == "http://gw:8091"
    assert env["WA_QR_DB_DSN"] == "postgresql://wa_qr:${WA_QR_DB_PASSWORD:-}@gw:5432/${WA_QR_DB_NAME:-}"
    for key in (
        "WA_QR_TOKEN", "WA_QR_STORE_KEY", "WA_AUDIO_MAX_BYTES", "WA_QR_BROWSER",
        "WA_QR_TYPING_MS_PER_CHAR", "WA_QR_TYPING_MIN_MS", "WA_QR_TYPING_MAX_MS",
        "WA_QR_READ_DELAY_MIN_MS", "WA_QR_READ_DELAY_MAX_MS", "WA_QR_RESUME_SPREAD_MS",
        "WA_QR_FETCH_WA_VERSION", "WA_QR_SENDS_PER_HOUR", "WA_QR_SENDS_PER_DAY",
    ):
        assert key in env, key
    assert sidecar["read_only"] is True
    assert sidecar["tmpfs"]
    assert sidecar["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in sidecar["security_opt"]
    assert sidecar["mem_limit"] == "512m"
    assert sidecar["pids_limit"] == 128
    assert sidecar["healthcheck"]["test"][-1].endswith("127.0.0.1:8090/health")
    assert set(sidecar["networks"]) == {"link", "egress"}
    assert compose["networks"]["link"]["internal"] is True
    assert "egress" in compose["networks"]
    all_ports = [port for service in services.values() for port in service.get("ports", [])]
    assert all_ports == ["${WA_QR_WG_PORT:-51820}:${WA_QR_WG_PORT:-51820}/udp"]


def test_stack_del_vps_sin_nombre_de_atentina():
    for name in ("docker-compose.yml", "Makefile", ".env.example"):
        text = (ROOT / "deploy" / "wa-qr-vps" / name).read_text()
        assert "atentina" not in text.lower(), name
    package = json.loads((ROOT / "wa-qr" / "package.json").read_text())
    assert package["name"] == "waqr-sidecar"
    assert "atentina" not in json.dumps(package).lower()
    assert "atentina" not in (ROOT / "wa-qr" / "package-lock.json").read_text().lower()


def test_makefile_del_vps_solo_tiene_operacion_basica():
    text = (ROOT / "deploy" / "wa-qr-vps" / "Makefile").read_text()
    for target in ("up:", "ps:", "logs:", "down:"):
        assert target in text
    assert "up -d --wait" in text
    assert "\nbackup:" not in text


def test_wa_qr_gw_de_desarrollo_hereda_el_de_produccion():
    dev = yaml.safe_load((ROOT / "docker-compose.dev.yml").read_text())["services"]
    assert "wa-qr" not in dev
    assert dev["wa-qr-gw"] == {"extends": {"file": "docker-compose.yml", "service": "wa-qr-gw"}}


def test_env_dev_apunta_al_gateway_y_tiene_las_claves_de_wireguard():
    text = (ROOT / ".env.dev.example").read_text()
    assert "WA_QR_URL=http://wa-qr-gw:8090" in text
    assert "WA_QR_STORE_KEY" not in text
    for key in ("WA_QR_WG_PRIVATE_KEY", "WA_QR_VPS_WG_PUBLIC_KEY", "WA_QR_VPS_ENDPOINT",
                "WA_QR_VPS_SSH", "WA_QR_VPS_SSH_KEY"):
        assert f"{key}=" in text, key


def test_dockerfile_wa_qr_fija_base_por_digest_y_no_guarda_sesiones():
    lines = (ROOT / "wa-qr" / "Dockerfile").read_text().splitlines()
    from_lines = [line for line in lines if line.startswith("FROM ")]
    assert len(from_lines) == 1
    image, digest = from_lines[0][5:].split("@", 1)
    assert image == "node:22-alpine"
    assert digest.startswith("sha256:") and len(digest) == 71
    text = "\n".join(lines)
    assert "npm ci" in text
    assert "mkdir -p /data" not in text


# --- boot.sh ---


def _boot_env(sandbox: Sandbox, **values: str) -> None:
    sandbox.copy("deploy/boot.sh")
    sandbox.env_file(DATA_DISK="", VLLM_TTS_VOICE="multi41", VLLM_TTS_MODEL="modelo", CLOUDFLARE_TUNNEL_TOKEN="t", **values)


def test_boot_con_registros_que_falla_llega_a_listo(sandbox):
    _boot_env(sandbox, REGISTROS_HEALTH_URL="http://127.0.0.1:8040/health")
    result = sandbox.run("deploy/boot.sh", FAKE_REGISTROS_UP_RC="1")
    assert result.returncode == 0, result.stderr
    assert "AVISO: Registros no arrancó" in result.stdout
    assert result.stdout.strip().endswith("listo")
    docker = sandbox.calls("docker")
    assert any("docker-compose.tunnel.yml up -d tunnel" in line for line in docker)
    assert any("livekit-sip-si-local" in line for line in sandbox.calls("make"))
    # Último paso, sin --wait.
    up = [line for line in docker if "--profile registros" in line]
    assert up == ["docker compose --profile registros up -d --no-deps registros"]
    assert docker[-1] == up[0]


def test_boot_sin_la_clave_no_intenta_registros(sandbox):
    _boot_env(sandbox)
    result = sandbox.run("deploy/boot.sh")
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("listo")
    assert not [line for line in sandbox.calls("docker") if "registros" in line]


def test_boot_con_wa_qr_gw_que_falla_llega_a_listo(sandbox):
    _boot_env(sandbox, WA_QR_VPS_ENDPOINT="64.176.22.8:51820")
    result = sandbox.run("deploy/boot.sh", FAKE_WA_QR_UP_RC="1")
    assert result.returncode == 0, result.stderr
    assert "AVISO: wa-qr-gw no arrancó" in result.stdout
    assert result.stdout.strip().endswith("listo")
    docker = sandbox.calls("docker")
    assert any("docker-compose.tunnel.yml up -d tunnel" in line for line in docker)
    up = [line for line in docker if "--profile wa-qr-gw" in line]
    assert up == ["docker compose --profile wa-qr-gw up -d --no-deps wa-qr-gw"]
    assert docker[-1] == up[0]


def test_boot_sin_wa_qr_endpoint_no_levanta_el_gw(sandbox):
    _boot_env(sandbox)
    result = sandbox.run("deploy/boot.sh")
    assert result.returncode == 0, result.stderr
    assert not [line for line in sandbox.calls("docker") if "wa-qr-gw" in line]


# --- backup.sh ---

BASE_COMMANDS = [
    """docker compose exec -T db sh -c pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner""",
    """docker compose exec -T db sh -c psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "select 1 from pg_database where datname = 'crm'\"""",
]
CRM_COMMAND = """docker compose exec -T db sh -c pg_dump -U "$POSTGRES_USER" -d crm --no-owner"""


def _backup_env(sandbox: Sandbox, **values: str) -> None:
    sandbox.copy("scripts/ops/backup.sh", "scripts/ops/lib.sh")
    (sandbox.root / "storage").mkdir()
    sandbox.env_file(DATA_DISK="", **values)


def _dumps(sandbox: Sandbox) -> list[str]:
    return sorted(p.name.rsplit("-", 2)[0] for p in (sandbox.backups / "db").glob("*.sql.gz"))


def _db_calls(sandbox: Sandbox) -> list[str]:
    return [line for line in sandbox.calls("docker") if "pg_dump" in line or "datname = " in line]


def _key(sandbox: Sandbox) -> None:
    key = sandbox.root / "deploy" / "backup-key.asc"
    key.parent.mkdir()
    key.write_text("llave")


def test_backup_sin_r2_hace_lo_de_siempre(sandbox):
    _backup_env(sandbox)
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode == 0, result.stderr
    assert _db_calls(sandbox) == BASE_COMMANDS
    assert _dumps(sandbox) == ["db"]
    assert not [line for line in sandbox.calls("docker") if " s3 " in line]
    assert (sandbox.state / "backup.ok").exists()


def test_backup_con_crm_y_sin_r2(sandbox):
    _backup_env(sandbox)
    result = sandbox.run("scripts/ops/backup.sh", FAKE_CRM="1")
    assert result.returncode == 0, result.stderr
    assert _db_calls(sandbox) == [*BASE_COMMANDS, CRM_COMMAND]
    assert _dumps(sandbox) == ["crm", "db"]


@pytest.mark.parametrize("value", ["registros", "registros,otra", "registros otra"])
def test_backup_con_la_variable_vuelca_cada_base_en_db(sandbox, value):
    _backup_env(sandbox, BACKUP_EXTRA_DBS=value)
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode == 0, result.stderr
    names = value.replace(",", " ").split()
    assert _dumps(sandbox) == sorted(["db", *names])
    dump = next((sandbox.backups / "db").glob("registros-*.sql.gz"))
    assert gzip.decompress(dump.read_bytes()).decode().strip().endswith(" registros")
    assert (sandbox.state / "backup.ok").exists()


def test_backup_con_base_inexistente_falla_sin_backup_ok(sandbox):
    _backup_env(sandbox, BACKUP_EXTRA_DBS="registros")
    result = sandbox.run("scripts/ops/backup.sh", FAKE_MISSING_DBS="registros")
    assert result.returncode != 0
    assert not (sandbox.state / "backup.ok").exists()


def test_backup_con_base_vacia_falla_sin_backup_ok(sandbox):
    _backup_env(sandbox, BACKUP_EXTRA_DBS="registros")
    result = sandbox.run("scripts/ops/backup.sh", FAKE_EMPTY_DBS="registros")
    assert result.returncode != 0
    assert "registros" in result.stderr
    assert not (sandbox.state / "backup.ok").exists()


@pytest.mark.parametrize("name", ["db", "con;punto"])
def test_backup_rechaza_un_nombre_invalido(sandbox, name):
    _backup_env(sandbox, BACKUP_EXTRA_DBS=name)
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode != 0
    assert "BACKUP_EXTRA_DBS" in result.stderr
    assert not (sandbox.state / "backup.ok").exists()


@pytest.mark.parametrize(("extra", "subidos"), [("", False), ("registros", True)])
def test_backup_sube_la_instantanea_cifrada_a_r2(sandbox, extra, subidos):
    _backup_env(sandbox, BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket", BACKUP_EXTRA_DBS=extra)
    _key(sandbox)
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode == 0, result.stderr
    assert any("registros.sql.gz.gpg" in line for line in sandbox.calls("gpg")) is subidos
    assert any("agents.json.gpg" in line for line in sandbox.calls("gpg"))
    assert not any("secrets.tar.gz.gpg" in line for line in sandbox.calls("gpg"))
    cp = [line for line in sandbox.calls("docker") if "s3 cp" in line]
    assert any("daily/" in line for line in cp)
    assert any("--endpoint-url https://cuenta.r2.cloudflarestorage.com" in line for line in cp)


def test_backup_incluye_secrets_cifrado(sandbox):
    _backup_env(sandbox, BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket")
    _key(sandbox)
    (sandbox.root / "secrets").mkdir()
    (sandbox.root / "secrets" / "ga.json").write_text("{}")
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode == 0, result.stderr
    assert any("secrets.tar.gz.gpg" in line for line in sandbox.calls("gpg"))
    assert list((sandbox.backups / "secrets").glob("secrets-*.tar.gz"))


def test_backup_espeja_audios_sin_line_spool(sandbox, tmp_path):
    rec = tmp_path / "audios"
    (rec / "conv").mkdir(parents=True)
    (rec / "conv" / "a.opus").write_text("x")
    (rec / "line-spool").mkdir()
    (rec / "line-spool" / "spool").write_text("x")
    _backup_env(sandbox, BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket", RECORDINGS_DIR=str(rec))
    _key(sandbox)
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode == 0, result.stderr
    sync = [line for line in sandbox.calls("docker") if "s3 sync" in line and "audios" in line]
    assert sync, sandbox.calls("docker")
    assert "line-spool/*" in sync[0]


def test_backup_con_r2_sin_llave_falla_sin_backup_ok(sandbox):
    _backup_env(sandbox, BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket")
    result = sandbox.run("scripts/ops/backup.sh")
    assert result.returncode != 0
    assert "make backup-key" in result.stderr
    assert not (sandbox.state / "backup.ok").exists()


def test_r2_setup_reemplaza_al_de_s3():
    assert (ROOT / "scripts" / "ops" / "r2-setup.sh").exists()
    assert not (ROOT / "scripts" / "ops" / "s3-setup.sh").exists()


def test_backup_if_due_no_repite_uno_reciente(sandbox):
    _backup_env(sandbox)
    (sandbox.state / "backup.ok").touch()
    result = sandbox.run("scripts/ops/backup.sh", "--if-due")
    assert result.returncode == 0, result.stderr
    assert not (sandbox.backups / "db").exists()


def test_cron_hace_dos_backups_diarios():
    lines = [line for line in (ROOT / "deploy" / "crontab").read_text().splitlines() if "backup.sh" in line]
    assert len(lines) == 2
    assert lines[0].startswith("0 0 * * *")
    assert lines[1].startswith("0 12 * * *")
    assert "--if-due" not in "\n".join(lines)


# --- backup-fetch.sh ---


@pytest.mark.parametrize(("name", "muestra"), [("registros.sql.gz.gpg", True), ("db.sql.gz.gpg", False)])
def test_backup_fetch_imprime_la_restauracion_solo_si_esta_el_archivo(sandbox, tmp_path, name, muestra):
    sandbox.copy("scripts/ops/backup-fetch.sh", "scripts/ops/lib.sh")
    sandbox.env_file(BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket")
    folder = tmp_path / "restore"
    folder.mkdir()
    (folder / name).write_text("cifrado")
    result = sandbox.run("scripts/ops/backup-fetch.sh", "20260101-0000", str(folder))
    assert result.returncode == 0, result.stderr
    assert (f"make registros-restore DUMP={folder}/registros.sql.gz" in result.stdout) is muestra


# --- healthcheck.sh ---


def _health_env(sandbox: Sandbox, **values: str) -> None:
    sandbox.copy("scripts/ops/healthcheck.sh")
    sandbox.env_file(DATA_DISK="", **values)
    (sandbox.state / "backup.ok").touch()


def test_healthcheck_sin_la_clave_no_chequea_registros(sandbox):
    _health_env(sandbox)
    result = sandbox.run("scripts/ops/healthcheck.sh", FAKE_REGISTROS_CODE="503")
    assert result.returncode == 0, result.stderr
    assert (sandbox.state / "health.state").read_text().strip() == "ok"
    assert not [line for line in sandbox.calls("curl") if "registros" in line]


def test_healthcheck_con_la_clave_y_503_da_falla(sandbox):
    _health_env(sandbox, REGISTROS_HEALTH_URL="https://registros.atentina.com.ar/health")
    result = sandbox.run("scripts/ops/healthcheck.sh", FAKE_REGISTROS_CODE="503")
    assert result.returncode != 0
    assert (sandbox.state / "health.state").read_text().strip() == "falla"
    assert "Registros sin /health" in (sandbox.state / "health.log").read_text()


def test_healthcheck_con_la_clave_y_200_da_ok(sandbox):
    _health_env(sandbox, REGISTROS_HEALTH_URL="https://registros.atentina.com.ar/health")
    result = sandbox.run("scripts/ops/healthcheck.sh", FAKE_REGISTROS_CODE="200")
    assert result.returncode == 0, result.stderr
    assert (sandbox.state / "health.state").read_text().strip() == "ok"


def test_backup_fetch_imprime_secrets_solo_si_esta_el_archivo(sandbox, tmp_path):
    sandbox.copy("scripts/ops/backup-fetch.sh", "scripts/ops/lib.sh")
    sandbox.env_file(BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket")
    folder = tmp_path / "restore"
    folder.mkdir()
    (folder / "secrets.tar.gz").write_text("x")
    result = sandbox.run("scripts/ops/backup-fetch.sh", "20260101-0000", str(folder))
    assert result.returncode == 0, result.stderr
    assert f"tar -xzf {folder}/secrets.tar.gz" in result.stdout


def test_backup_fetch_baja_audios_con_audios_1(sandbox, tmp_path):
    sandbox.copy("scripts/ops/backup-fetch.sh", "scripts/ops/lib.sh")
    rec = tmp_path / "audios"
    sandbox.env_file(BACKUP_R2_ACCOUNT_ID="cuenta", BACKUP_R2_BUCKET="bucket", RECORDINGS_DIR=str(rec))
    folder = tmp_path / "restore"
    folder.mkdir()
    result = sandbox.run("scripts/ops/backup-fetch.sh", "20260101-0000", str(folder), AUDIOS="1")
    assert result.returncode == 0, result.stderr
    assert any("s3 sync" in line and "audios" in line for line in sandbox.calls("docker"))


def test_healthcheck_con_wa_qr_sano_da_ok(sandbox):
    _health_env(sandbox, WA_QR_VPS_ENDPOINT="64.176.22.8:51820")
    result = sandbox.run("scripts/ops/healthcheck.sh", FAKE_WG_TS=str(int(time.time())),
                         FAKE_WAQR_HEALTH='{"status":"ok"}')
    assert result.returncode == 0, result.stderr
    assert (sandbox.state / "health.state").read_text().strip() == "ok"


def test_healthcheck_con_wa_qr_sin_handshake_ni_health_da_falla(sandbox):
    _health_env(sandbox, WA_QR_VPS_ENDPOINT="64.176.22.8:51820")
    result = sandbox.run("scripts/ops/healthcheck.sh")
    assert result.returncode != 0
    log = (sandbox.state / "health.log").read_text()
    assert "túnel de WhatsApp por QR sin handshake reciente" in log
    assert "sidecar de WhatsApp por QR sin /health por el túnel" in log


def test_healthcheck_sin_wa_qr_endpoint_no_chequea_el_gw(sandbox):
    _health_env(sandbox)
    result = sandbox.run("scripts/ops/healthcheck.sh")
    assert result.returncode == 0, result.stderr
    docker = sandbox.calls("docker")
    assert not [line for line in docker if "wg show" in line or "8090/health" in line or "wa-qr-gw" in line]


def test_healthcheck_avisa_si_el_backup_tiene_mas_de_14_h(sandbox):
    _health_env(sandbox)
    old = time.time() - 15 * 3600
    os.utime(sandbox.state / "backup.ok", (old, old))
    result = sandbox.run("scripts/ops/healthcheck.sh", FAKE_REGISTROS_CODE="200")
    assert result.returncode != 0
    assert "sin backup completo en 14 h" in (sandbox.state / "health.log").read_text()
