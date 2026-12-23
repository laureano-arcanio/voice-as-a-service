"""App HTTP: API en /api/v1 y la UI (SPA de web/, ya compilada) en el resto.

Publicada a internet por el tunel (app.atentina.com.ar, sin Cloudflare Access): tope de
cuerpo, chequeo de Origin (CSRF) y headers de seguridad con CSP en api/http.py.
"""
import asyncio
import contextlib
import logging
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.staticfiles import StaticFiles

from .api import call_link_host, errors, internal_metrics, internal_wa_qr, phone_app_host, web_chat_host
from .api import oauth as oauth_routes
from .api.deps import _bearer, get_db, get_principal, require_admin
from .api.http import (
    BodyLimitMiddleware,
    CsrfMiddleware,
    HttpsRedirectMiddleware,
    SecurityHeadersMiddleware,
)
from .api.routers import (
    admin_llm,
    agent_tests,
    agents,
    api_keys,
    api_requests,
    auth,
    billing,
    blocked_numbers,
    branding,
    call_links,
    calls,
    campaigns,
    clients,
    consumer_requests,
    contacts,
    conversations,
    demo,
    direct_calls,
    messages,
    handoff,
    inference,
    knowledge,
    legal_versions,
    llm_connections,
    llm_params,
    mcp_usage,
    onboarding,
    phone_numbers,
    plan,
    reports,
    studio,
    system,
    tiers,
    tools,
    users,
    variables,
    voices,
    wa_campaigns,
    web_chats,
    web_widgets,
    whatsapp,
    whatsapp_qr,
)
from .billing import webhook as mp_webhook
from .billing.loop import billing_loop
from .campaigns.callbacks import callback_loop
from .campaigns.loop import campaign_loop
from .config import settings
from .conversation.analysis import analysis_loop
from .conversation.workflows import post_call_loop
from .mcp import server as mcp_server
from .services.demo import allowed_origins
from .services.line_recordings import line_recordings_loop
from .services.line_spool import line_spool_loop
from .services.media_store import media_sweep_loop
from .services.knowledge import knowledge_embed_loop
from .services.web_chats import web_chat_loop
from .agent_tests.runs import agent_tests_loop
from .services.studio import studio_loop
from .whatsapp import webhook as wa_webhook
from .whatsapp.service import handoff_loop, sweep_loop

logger = logging.getLogger(__name__)
API_PREFIX = "/api/v1"


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # Catalogo de inferencia (DbCatalog): carga una vez en forma sincronica al arrancar y despues lo refresca
    # cada 30 s un hilo, fuera del event loop (app/llm/catalog.py). Si la base falla o no tiene default, usa el .env.
    from .llm.catalog import get_catalog
    get_catalog()
    # Fin de los chats de WhatsApp vencidos, como el corte de una llamada (app/whatsapp/service.py).
    sweep = asyncio.create_task(sweep_loop())
    # Campañas salientes: envio de WhatsApp (app/whatsapp/sender.py) y llamadas (app/campaigns/dialer.py).
    sending = asyncio.create_task(campaign_loop())
    # Webhook de las campañas: entrega con reintentos, aparte para que uno lento no frene el envio (app/campaigns/callbacks.py).
    webhooks = asyncio.create_task(callback_loop())
    # Vencimientos de los planes pagos y registros sin activar (app/billing/loop.py).
    billing_sweep = asyncio.create_task(billing_loop(settings.billing_tick_seconds))
    # Texto a voz y transcripcion, de a un trabajo por motor (app/services/studio.py).
    studio_jobs = asyncio.create_task(studio_loop())
    # Casos de prueba de los agentes: una corrida a la vez (app/agent_tests/runs.py).
    agent_tests = asyncio.create_task(agent_tests_loop())
    # Post-call de los agentes (app/conversation/workflows.py).
    post_calls = asyncio.create_task(post_call_loop())
    # Extraccion final de las llamadas de voz, fuera del proceso de la llamada (app/conversation/analysis.py).
    analyses = asyncio.create_task(analysis_loop())
    # Rotacion por WhatsApp de texto: tramos vencidos y entregas por retomar (app/whatsapp/handoffs.py).
    wa_handoffs = asyncio.create_task(handoff_loop())
    # Marcadores de la grabacion completa de las entrantes, como dice la base (app/services/line_spool.py).
    line_spool = asyncio.create_task(line_spool_loop())
    # Grabaciones completas terminadas: a Ogg/Opus en la conversacion (app/services/line_recordings.py).
    line_recordings = asyncio.create_task(line_recordings_loop())
    # Chats web sin mensajes del visitante: cierre y extraccion final (app/services/web_chats.py).
    web_chats_sweep = asyncio.create_task(web_chat_loop())
    # Medios de las herramientas vencidos y archivos huerfanos (app/services/media_store.py).
    media_sweep = asyncio.create_task(media_sweep_loop())
    # Embeddings de la base de conocimiento que quedaron en NULL (app/services/knowledge.py).
    knowledge_embed = asyncio.create_task(knowledge_embed_loop())
    yield
    sweep.cancel()
    sending.cancel()
    webhooks.cancel()
    billing_sweep.cancel()
    studio_jobs.cancel()
    agent_tests.cancel()
    post_calls.cancel()
    analyses.cancel()
    wa_handoffs.cancel()
    line_spool.cancel()
    line_recordings.cancel()
    web_chats_sweep.cancel()
    media_sweep.cancel()
    knowledge_embed.cancel()


def create_app() -> FastAPI:
    if not settings.auth_secret:
        raise RuntimeError("Falta AUTH_SECRET en .env (firma de las sesiones): `openssl rand -hex 32`")
    # Docs y OpenAPI propios (abajo), no los publicos de FastAPI. `make openapi` usa app.openapi().
    app = FastAPI(title="Voice as a Service", version="1.0.0", docs_url=None, openapi_url=None, redoc_url=None,
                  lifespan=lifespan)
    # El import CSV y la subida de medios de conocimiento dejan el body documentado a mano
    # (`openapi_extra`), así que FastAPI no registra sus esquemas en components; los suma el router.
    _base_openapi = app.openapi

    def _openapi() -> dict:
        schema = _base_openapi()
        schemas = schema.setdefault("components", {}).setdefault("schemas", {})
        for name, extra in knowledge.EXTRA_SCHEMAS.items():
            schemas.setdefault(name, extra)
        return schema

    app.openapi = _openapi
    errors.install(app)
    wa_webhook.install_logging()
    mp_webhook.install_logging()
    # Middlewares: el ultimo agregado es el de afuera. Orden de afuera hacia adentro:
    # http -> https por el tunel, headers (tambien en los 403/413), CORS (la demo de la
    # landing, sin credenciales), tope de cuerpo, CSRF, los hosts del link para llamar, del teléfono
    # y del chat web.
    app.add_middleware(phone_app_host.PhoneAppHostMiddleware)
    app.add_middleware(call_link_host.CallLinkHostMiddleware)
    app.add_middleware(web_chat_host.WebChatHostMiddleware)
    app.add_middleware(CsrfMiddleware)
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(CORSMiddleware, allow_origins=allowed_origins(), allow_methods=["GET", "POST"],
                       allow_headers=["Authorization", "Content-Type"], expose_headers=["Retry-After"], max_age=600)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(HttpsRedirectMiddleware)

    api = APIRouter(prefix=API_PREFIX)
    for module in (auth, tiers, clients, phone_numbers, agents, agent_tests, users, api_keys, calls, messages, conversations, voices, studio,
                   whatsapp, whatsapp_qr, wa_campaigns, campaigns, contacts, inference, demo, billing, llm_connections,
                   llm_params, admin_llm, call_links, blocked_numbers, api_requests, handoff, plan, mcp_usage,
                   consumer_requests, legal_versions, tools, branding, reports, direct_calls, system, onboarding,
                   variables, web_widgets, web_chats, knowledge):
        api.include_router(module.router)
    api.include_router(oauth_routes.api_router)
    app.include_router(api)
    _mount_docs(app)
    # Fuera de /api/v1 y antes de _mount_spa (su catch-all es GET y tragaria /wa/webhook).
    app.include_router(wa_webhook.router)
    app.include_router(mp_webhook.router)
    # Pagina publica del link para llamar a un agente (/llamar/<token>; en su host, /<token>).
    app.include_router(call_link_host.router)
    # Chat web embebible: el loader, el iframe (/chat/w/<token>) y la pagina de prueba (host chat.).
    app.include_router(web_chat_host.router)
    # Teléfono del equipo, tipo app de Android (/movil; en su host, /).
    app.include_router(phone_app_host.router)
    # Servidor MCP para los agentes de IA de los clientes (docs/features/MCP.md).
    app.include_router(mcp_server.router)
    app.include_router(oauth_routes.router)
    # Metricas de la plataforma para Prometheus (docs/OBSERVABILIDAD.md), con MONITORING_TOKEN.
    app.include_router(internal_metrics.router)
    # Eventos del sidecar wa-qr (docs/features/WHATSAPP_QR.md), con WA_QR_TOKEN.
    app.include_router(internal_wa_qr.router)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"ok": True}

    _mount_spa(app)
    return app


SWAGGER_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
               "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
               "img-src 'self' data: https://fastapi.tiangolo.com; frame-ancestors 'none'")


def _docs_access(request: Request, db: Annotated[object, Depends(get_db)],
                 creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]) -> None:
    """API_DOCS: off -> 404; admin -> sesion o token de admin; public -> sin auth."""
    if settings.api_docs == "off":
        raise HTTPException(404)
    if settings.api_docs == "admin":
        require_admin(get_principal(request, db, creds))


def _mount_docs(app: FastAPI) -> None:
    """Swagger y OpenAPI en /api/v1, solo para admins por defecto (settings.api_docs)."""
    @app.get(f"{API_PREFIX}/openapi.json", include_in_schema=False, dependencies=[Depends(_docs_access)])
    def openapi_json():
        return JSONResponse(app.openapi())

    @app.get(f"{API_PREFIX}/docs", include_in_schema=False, dependencies=[Depends(_docs_access)])
    def swagger():
        html = get_swagger_ui_html(openapi_url=f"{API_PREFIX}/openapi.json", title=f"{app.title} - API")
        html.headers["Content-Security-Policy"] = SWAGGER_CSP
        return html


def _mount_spa(app: FastAPI) -> None:
    """Sirve el build de la SPA; cualquier ruta que no sea de la API devuelve
    index.html y la resuelve React Router."""
    dist = settings.web_dist_dir
    index = dist / "index.html"
    if not index.exists():
        logger.warning("Sin build de la UI en %s (cd web && npm run build): solo API", dist)
        return
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        file = (dist / path).resolve()
        if path and file.is_file() and dist.resolve() in file.parents:
            return FileResponse(file)
        # index.html sin cache: apunta a los assets con hash de cada build.
        return FileResponse(index, headers={"Cache-Control": "no-cache"})


app = create_app()
