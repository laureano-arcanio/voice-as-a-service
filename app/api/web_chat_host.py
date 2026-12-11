"""Pagina publica del chat web embebible (docs/features/CHAT_WEB.md).

- `GET /chat/widget.js`: el loader (web/public/widget.js, copiado al build) que crea la burbuja.
- `GET /chat/w/{token}`: web/dist/chat.html (entrada aparte del build de web/) con los datos del widget
  completados en el server. CSP propia con `frame-ancestors` de los dominios del widget: es lo unico que
  decide en que sitios se puede mostrar. 404 o revocado: `frame-ancestors 'none'`.
- `GET /chat/prueba/{token}`: pagina de prueba misma-origen, para ver la burbuja sin pegar el snippet.
- WebChatHostMiddleware: con el Host de WEB_CHAT_BASE_URL (chat.atentina.com.ar), `/widget.js`,
  `/w/<token>` y `/prueba/<token>` van a `/chat/...`; pasan los assets y la API publica de widgets; el
  panel y el resto de la API no existen en ese host.
"""
import html
import re
from urllib.parse import urlparse

from fastapi import APIRouter
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from ..config import settings
from ..services import web_widgets as service
from ..services.errors import NotFound
from .call_link_host import _json_for_html
from .deps import DB

router = APIRouter(include_in_schema=False)

PAGE = "chat.html"
HEAD_MARK = "<!--CHAT_HEAD-->"
DATA_MARK = "<!--CHAT_DATA-->"
TURNSTILE = "https://challenges.cloudflare.com"
TOKEN_PATH = re.compile(r"^/(w|prueba)/([A-Za-z0-9_-]{8,32})/?$")
# Lo unico que se sirve en el host del chat, ademas de las tres rutas reescritas.
ALLOWED_PREFIXES = ("/assets/", "/api/v1/public/web-widgets/")
ALLOWED_FILES = ("/favicon.svg", "/atentina-mark.svg", "/atentina-logo.svg", "/robots.txt")

HEADERS = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex",
    "Permissions-Policy": "microphone=(), camera=(), geolocation=(), payment=()",
}
TEST_CSP = "default-src 'none'; script-src 'self'; frame-src 'self'; style-src 'unsafe-inline'"


def chat_host() -> str:
    return (urlparse(settings.web_chat_base_url).hostname or "").lower() if settings.web_chat_base_url else ""


def panel_origins() -> list[str]:
    return [o.strip().rstrip("/") for o in settings.app_origins.split(",") if o.strip()]


def _frame_ancestors(view: service.PublicView | None) -> str:
    if view is None:
        return "'none'"
    out = ["'self'", *panel_origins()]
    domains = service.frame_ancestors(view.allowed_origins)
    if domains:
        out.append(domains)
    return " ".join(dict.fromkeys(out))


def content_security_policy(view: service.PublicView | None) -> str:
    """La CSP del iframe. `frame-ancestors` solo lleva dominios ya guardados y re-validados (T3)."""
    return "; ".join([
        "default-src 'self'",
        f"script-src 'self' {TURNSTILE}",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        f"frame-src {TURNSTILE}",
        "object-src 'none'",
        "base-uri 'self'",
        "form-action 'self'",
        f"frame-ancestors {_frame_ancestors(view)}",
    ])


def _data(view: service.PublicView | None) -> dict:
    if view is None:
        return {"found": False}
    return {
        "found": True,
        "token": view.token,
        "available": view.available,
        "title": view.title,
        "subtitle": view.subtitle,
        "image_url": view.image_url,
        "color": view.color,
        "position": view.position,
        "welcome_text": view.welcome_text,
        "privacy_url": view.privacy_url,
        "hide_branding": view.hide_branding,
        "turnstile_site_key": settings.turnstile_site_key,
        "allowed_hosts": list(view.allowed_origins),
        "panel_origins": panel_origins(),
        "api_base": "/api/v1/public/web-widgets",
        "home_url": settings.site_url,
    }


def render(template: str, view: service.PublicView | None) -> str:
    """La pagina con el titulo y los datos del widget. Sin `view`: la del chat inexistente o revocado."""
    title = "Chat no disponible" if view is None else f"Chat con {view.title}"
    head = "\n    ".join([
        f"<title>{html.escape(title)}</title>",
        '<meta name="robots" content="noindex, nofollow" />',
    ])
    body = f'<script type="application/json" id="chat-data">{_json_for_html(_data(view))}</script>'
    return template.replace(HEAD_MARK, head, 1).replace(DATA_MARK, body, 1)


@router.get("/chat/widget.js")
def widget_loader():
    path = settings.web_dist_dir / "widget.js"
    if not path.is_file():
        return HTMLResponse("Sin build de la UI (cd web && npm run build)", status_code=503)
    return FileResponse(path, media_type="application/javascript",
                        headers={"Cache-Control": "public, max-age=300"})


@router.get("/chat/w/{token}")
def chat_page(token: str, db: DB):
    page = settings.web_dist_dir / PAGE
    if not page.exists():
        return HTMLResponse("Sin build de la UI (cd web && npm run build)", status_code=503)
    try:
        view, status = service.public_view(db, token), 200
    except NotFound:
        view, status = None, 404
    headers = {**HEADERS, "Content-Security-Policy": content_security_policy(view)}
    return HTMLResponse(render(page.read_text(encoding="utf-8"), view), status_code=status, headers=headers)


@router.get("/chat/prueba/{token}")
def test_page(token: str):
    """Sitio de ejemplo misma-origen con el snippet: sirve para ver la burbuja sin pegar nada. El loader
    va en `../widget.js`, que resuelve a `/chat/widget.js` en el panel y a `/widget.js` en el host del chat."""
    token = html.escape(token, quote=True)
    doc = f"""<!doctype html>
<html lang="es-AR">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Página de prueba del chat web</title>
  <style>
    body {{ font-family: system-ui, sans-serif; margin: 0; padding: 4rem 1.5rem; color: #1f2937; }}
    main {{ max-width: 42rem; margin: 0 auto; }}
    h1 {{ font-size: 1.5rem; }}
    p {{ line-height: 1.6; }}
  </style>
</head>
<body>
  <main>
    <h1>Página de prueba del chat web</h1>
    <p>Este es un sitio de ejemplo. Si el dominio está permitido, la burbuja aparece abajo.</p>
    <p>Mientras está abierta, probá el chat; al cerrarla vuelve la burbuja.</p>
  </main>
  <script src="../widget.js" data-widget="{token}" async></script>
</body>
</html>"""
    return HTMLResponse(doc, headers={**HEADERS, "Content-Security-Policy": TEST_CSP})


class WebChatHostMiddleware:
    """Con Host == el de WEB_CHAT_BASE_URL: `/widget.js`, `/w/<token>` y `/prueba/<token>` -> `/chat/...`,
    `/` -> la landing, pasan los assets y la API publica de widgets, y el resto es 404."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        host = chat_host()
        if scope["type"] != "http" or not host:
            return await self.app(scope, receive, send)
        request_host = dict(scope["headers"]).get(b"host", b"").decode("latin-1").split(":")[0].lower()
        if request_host != host:
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path == "/":
            return await RedirectResponse(settings.site_url, status_code=302)(scope, receive, send)
        if path == "/widget.js":
            new = "/chat/widget.js"
            return await self.app({**scope, "path": new, "raw_path": new.encode()}, receive, send)
        if match := TOKEN_PATH.match(path):
            new = f"/chat/{match.group(1)}/{match.group(2)}"
            return await self.app({**scope, "path": new, "raw_path": new.encode()}, receive, send)
        if path.startswith(ALLOWED_PREFIXES) or path in ALLOWED_FILES:
            return await self.app(scope, receive, send)
        await HTMLResponse("No encontrado", status_code=404)(scope, receive, send)
