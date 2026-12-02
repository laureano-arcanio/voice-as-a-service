"""Catalogo para el editor del agente: los parametros de generacion por proveedor (app/llm/params.py)
y los proveedores de OpenRouter que atienden un modelo (app/llm/openrouter.py)."""
from fastapi import APIRouter

from ...llm.catalog import get_catalog
from ...llm.openrouter import provider_catalog
from ...llm.params import CATALOG, PROVIDER_LABELS, for_provider
from ...llm.spec import ModelSpec
from ..deps import UserPrincipal
from ..schemas import LlmParamsOut, LlmParamSpec, LlmProviderSpec, OpenRouterProviderOut

router = APIRouter(prefix="/llm", tags=["llm"])


def _local_defaults(spec: ModelSpec) -> dict:
    """Lo que manda el modelo de la plataforma si el agente no toca nada: sus defaults (app/llm/catalog.py) y el
    tope del razonamiento. Lo que no esta definido lo decide el servidor."""
    return {**spec.defaults, **{k: v for k, v in spec.thinking_defaults.items() if k not in spec.defaults}}


@router.get("/params", response_model=LlmParamsOut)
def llm_params(p: UserPrincipal):
    """El catalogo, por proveedor, con los defaults del LLM local. Solo lectura."""
    providers = [
        LlmProviderSpec(kind=kind, label=PROVIDER_LABELS[kind],
                        params=[LlmParamSpec(name=par.name, label=par.label, type=par.type,
                                             minimum=par.minimum, maximum=par.maximum,
                                             choices=list(par.choices), hint=par.hint)
                                for par in for_provider(kind)])
        for kind in (k for k in CATALOG["temperature"].providers)
    ]
    spec = get_catalog().default()
    return LlmParamsOut(
        local_model=spec.model,
        local_defaults=_local_defaults(spec),
        providers=providers)


@router.get("/openrouter-providers", response_model=list[OpenRouterProviderOut])
async def openrouter_providers(model: str, p: UserPrincipal):
    """Los proveedores de OpenRouter que atienden un modelo: los tags que van en `provider.only` de una
    etapa. Se pide a la URL publica de endpoints sin la clave del cliente, con cache de 5 min por modelo;
    modelo invalido, de red caido o inexistente -> 422 (la UI deja escribir el tag a mano)."""
    return await provider_catalog(model)
