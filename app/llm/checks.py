"""Pruebas compartidas de un servidor de LLM: la salida JSON guiada de una conexion (BYOK o modelo del
catalogo de Atentina) y el listado de modelos servidos.

Reciben un cliente ya armado (`LLMClient` o `AnthropicClient`): no saben de conexiones ni de filas.
"""
import json
import time

import anthropic
import openai

from .anthropic_client import AnthropicClient
from .client import LLMClient

# Errores de cualquiera de los dos SDK, por lo que significan.
AUTH_ERRORS = (openai.AuthenticationError, openai.PermissionDeniedError,
               anthropic.AuthenticationError, anthropic.PermissionDeniedError)
NOT_FOUND_ERRORS = (openai.NotFoundError, anthropic.NotFoundError)
RATE_ERRORS = (openai.RateLimitError, anthropic.RateLimitError)
NETWORK_ERRORS = (openai.APIConnectionError, openai.APITimeoutError,
                  anthropic.APIConnectionError, anthropic.APITimeoutError)
BAD_REQUEST_ERRORS = (openai.BadRequestError, anthropic.BadRequestError, ValueError)

# La plataforma exige salida JSON guiada (json_schema): un proveedor o modelo que no la soporta no sirve
# para la extraccion de datos. Tope 2048: un razonador gasta tokens pensando y con un tope chico agota la
# respuesta sin llegar al content.
TEST_SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
               "additionalProperties": False}
TEST_MAX_TOKENS = 2048


async def probe(client: LLMClient | AnthropicClient) -> tuple[bool, str]:
    """(ok, detalle) de la prueba de salida JSON guiada de ese cliente y modelo."""
    started = time.perf_counter()
    try:
        raw, _ = await client.structured(
            [{"role": "user", "content": "Devolvé un objeto JSON con la clave ok en true."}],
            TEST_SCHEMA, "test", max_tokens=TEST_MAX_TOKENS)
    except AUTH_ERRORS:
        return False, "clave inválida o sin permiso"
    except NOT_FOUND_ERRORS as e:
        return False, f"modelo {client.model!r} inexistente o URL incorrecta: {str(e)[:160]}"
    except RATE_ERRORS:
        return False, "límite de uso del proveedor (429)"
    except NETWORK_ERRORS as e:
        return False, f"sin conexión con el proveedor: {type(e).__name__}"
    except BAD_REQUEST_ERRORS as e:      # 400 del proveedor; el parseo de raw va afuera (ValueError esta aca)
        return False, f"el proveedor no soporta lo que pide la plataforma: {str(e)[:160]}"
    if not raw:
        return False, "respuesta vacía: el modelo agotó el tope razonando (sin content)"
    try:
        data = json.loads(raw)
    except ValueError:                   # JSONDecodeError: la respuesta vino, pero no es JSON
        return False, "la respuesta no fue JSON"
    if isinstance(data, dict) and data.get("ok") is True:
        return True, f"json_schema · {round((time.perf_counter() - started) * 1000)} ms"
    return False, "la respuesta no cumplió el esquema"


async def list_models(client: LLMClient | AnthropicClient) -> list[str]:
    """Los modelos que sirve el proveedor (los que lista su API)."""
    if isinstance(client, AnthropicClient):
        return sorted([m.id async for m in client.client.models.list(limit=100)])
    page = await client.client.models.list()
    return sorted(m.id for m in page.data)
