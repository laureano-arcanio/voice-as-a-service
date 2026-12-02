"""Catalogo para el editor del agente: los parametros de generacion por proveedor (app/llm/params.py), los
modelos de Atentina disponibles para el cliente (app/llm/catalog.py) y los proveedores de OpenRouter que atienden
un modelo (app/llm/openrouter.py)."""
from fastapi import APIRouter

from ...llm.catalog import CatalogEntry, get_catalog
from ...llm.openrouter import provider_catalog
from ...llm.params import CATALOG, PROVIDER_LABELS, for_provider
from ...llm.spec import ModelSpec
from ..deps import UserPrincipal
from ..schemas import LlmModelOut, LlmParamsOut, LlmParamSpec, LlmProviderSpec, OpenRouterProviderOut

router = APIRouter(prefix="/llm", tags=["llm"])


def _local_defaults(spec: ModelSpec) -> dict:
    """Lo que manda el modelo de la plataforma si el agente no toca nada: sus defaults (app/llm/catalog.py) y el
    tope del razonamiento. Lo que no esta definido lo decide el servidor."""
    return {**spec.defaults, **{k: v for k, v in spec.thinking_defaults.items() if k not in spec.defaults}}


def _model_out(slug: str, entry: CatalogEntry, spec: ModelSpec) -> LlmModelOut:
    """Un modelo del catalogo sin su servidor ni su key: lo que el editor necesita para listarlo y validar."""
    return LlmModelOut(slug=slug, label=entry.label, description=entry.description, is_default=entry.is_default,
                       params=sorted(spec.dialect.params), defaults=dict(spec.defaults),
                       thinking_defaults=dict(spec.thinking_defaults))


def _models(p: UserPrincipal) -> list[LlmModelOut]:
    """Los modelos habilitados y disponibles para el cliente del principal, el default primero."""
    catalog = get_catalog()
    out = []
    for slug, entry in catalog.entries().items():
        spec = catalog.get(slug)
        if spec is None or not entry.enabled or not catalog.available(slug, p.client_id):
            continue
        out.append(_model_out(slug, entry, spec))
    return sorted(out, key=lambda m: (not m.is_default, m.label.lower(), m.slug))


@router.get("/models", response_model=list[LlmModelOut])
def llm_models(p: UserPrincipal):
    """Los modelos de Atentina que puede usar el cliente: `model` sin `connection` en una etapa y
    `analysis.llm.model` de la definicion. Solo lectura."""
    return _models(p)


@router.get("/params", response_model=LlmParamsOut)
def llm_params(p: UserPrincipal):
    """El catalogo, por proveedor, con los defaults del LLM local y los modelos de Atentina del cliente. Solo
    lectura."""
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
        providers=providers,
        models=_models(p))


@router.get("/openrouter-providers", response_model=list[OpenRouterProviderOut])
async def openrouter_providers(model: str, p: UserPrincipal):
    """Los proveedores de OpenRouter que atienden un modelo: los tags que van en `provider.only` de una
    etapa. Se pide a la URL publica de endpoints sin la clave del cliente, con cache de 5 min por modelo;
    modelo invalido, de red caido o inexistente -> 422 (la UI deja escribir el tag a mano)."""
    return await provider_catalog(model)
