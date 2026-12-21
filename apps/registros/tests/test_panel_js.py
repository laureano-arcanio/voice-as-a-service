"""Ejecuta las pruebas de JS del panel con Node (la imagen de tests trae node en la etapa test)."""
import shutil
import subprocess
from pathlib import Path

JS_TESTS = Path(__file__).with_name("js")


def test_panel_js():
    node = shutil.which("node")
    assert node, "Falta node en la imagen de tests (etapa test del Dockerfile)"
    result = subprocess.run(
        [node, "--test", str(JS_TESTS / "panel.test.mjs")],
        capture_output=True, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
