"""API falsa para probar las herramientas del cliente (tests y `make e2e-tools`, docs/features/HERRAMIENTAS.md).

Un negocio de turnos y cobranzas: exige auth en cada ruta, verifica la firma X-Atentina-Signature
cuando viene, y guarda cada pedido recibido en `RECEIVED` (y en GET /_received) para comprobar que
llego lo que el agente pidio.

    python scripts/tools/mock_api.py --port 8765

Credenciales (las mismas en los tests y en el e2e):
    Bearer:   MOCK_TOKEN
    API key:  MOCK_KEY (header X-API-Key o ?key=)
    Basic:    atentina / MOCK_PASSWORD
    OAuth2:   client_id mock-client, secret MOCK_CLIENT_SECRET -> token dinamico
    Firma:    MOCK_SIGNING_SECRET
"""
import argparse
import asyncio
import base64
import fractions
import hashlib
import hmac
import io
import secrets
import time
import zlib
from functools import lru_cache

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response, StreamingResponse

TOKEN = "mock-token-7f3a9c21d4"
API_KEY = "mock-key-5b8e2f61aa"
USER, PASSWORD = "atentina", "mock-password-9d1c"
CLIENT_ID, CLIENT_SECRET = "mock-client", "mock-client-secret-c0ffee42"
SIGNING_SECRET = "mock-signing-secret-1a2b3c4d"

RECEIVED: list[dict] = []
_oauth_tokens: set[str] = set()
_fails: dict[str, int] = {}

TURNOS = {
    "centro": {"nombre": "Sucursal Centro", "libres": {"2026-11-05": ["10:00", "11:30", "16:00"],
                                                        "2026-11-06": ["09:00"]}},
    "norte": {"nombre": "Sucursal Norte", "libres": {"2026-11-05": ["15:00"]}},
}
DEUDORES = {"30111222": {"id": 71, "nombre": "Ana Gómez", "saldo": 15400.5, "vencimiento": "2026-11-10"},
            "27999888": {"id": 72, "nombre": "Luis Pérez", "saldo": 0, "vencimiento": None}}

app = FastAPI(title="mock-api")


async def _record(request: Request) -> dict:
    body = await request.body()
    entry = {"method": request.method, "path": request.url.path, "query": dict(request.query_params),
             "headers": {k.lower(): v for k, v in request.headers.items()}, "body": body.decode(errors="replace"),
             "signature_ok": None}
    if sig := request.headers.get("x-atentina-signature"):
        parts = dict(p.split("=", 1) for p in sig.split(",") if "=" in p)
        expected = hmac.new(SIGNING_SECRET.encode(), f"{parts.get('t')}.".encode() + body, hashlib.sha256).hexdigest()
        entry["signature_ok"] = hmac.compare_digest(expected, parts.get("v1", "")) and \
            abs(time.time() - int(parts.get("t", 0))) < 300
    RECEIVED.append(entry)
    return entry


def _bearer(request: Request, valid: set[str]) -> None:
    auth = request.headers.get("authorization", "")
    if not auth.startswith("Bearer ") or auth[7:] not in valid:
        raise HTTPException(401, "token invalido")


@app.get("/_received")
def received():
    return RECEIVED


@app.delete("/_received")
def clear():
    RECEIVED.clear()
    return {"ok": True}


@app.get("/sucursales/{sucursal}/turnos")
async def turnos(sucursal: str, request: Request, fecha: str | None = None):
    await _record(request)
    _bearer(request, {TOKEN})
    if sucursal not in TURNOS:
        raise HTTPException(404, f"No existe la sucursal {sucursal}")
    s = TURNOS[sucursal]
    libres = s["libres"].get(fecha, []) if fecha else s["libres"]
    return {"sucursal": {"id": sucursal, "nombre": s["nombre"]}, "fecha": fecha, "turnos": libres}


@app.post("/reservas")
async def reservar(request: Request):
    entry = await _record(request)
    _bearer(request, {TOKEN})
    if entry["signature_ok"] is False:
        raise HTTPException(401, "firma invalida")
    data = await request.json()
    for key in ("sucursal", "fecha", "hora", "nombre"):
        if not data.get(key):
            raise HTTPException(422, f"falta {key}")
    if data["hora"] not in TURNOS.get(data["sucursal"], {}).get("libres", {}).get(data["fecha"], []):
        raise HTTPException(409, "Ese horario no está libre")
    return {"reserva": {"id": "R-" + secrets.token_hex(3).upper(), **data}, "estado": "confirmada"}


@app.get("/deudores")
async def deudores(request: Request, dni: str):
    await _record(request)
    if request.headers.get("x-api-key") != API_KEY and request.query_params.get("key") != API_KEY:
        raise HTTPException(401, "key invalida")
    if dni not in DEUDORES:
        return {"encontrado": False}
    return {"encontrado": True, "cliente": DEUDORES[dni]}


PEDIDOS = {"123": {"estado": "en camino", "llega": "2026-11-04"}, "456": {"estado": "entregado", "llega": None}}


@app.get("/pedidos/{pedido}")
async def pedido(pedido: str, request: Request):
    await _record(request)
    _bearer(request, {TOKEN})
    if pedido not in PEDIDOS:
        raise HTTPException(404, f"No existe el pedido {pedido}")
    return {"pedido": pedido, **PEDIDOS[pedido]}


@app.get("/basic")
async def basic(request: Request):
    await _record(request)
    expected = "Basic " + base64.b64encode(f"{USER}:{PASSWORD}".encode()).decode()
    if request.headers.get("authorization") != expected:
        raise HTTPException(401, "basic invalido")
    return {"ok": True, "usuario": USER}


@app.post("/oauth/token")
async def oauth_token(request: Request):
    await _record(request)
    form = dict(await request.form())
    client_id, client_secret = form.get("client_id"), form.get("client_secret")
    if auth := request.headers.get("authorization"):
        client_id, _, client_secret = base64.b64decode(auth[6:]).decode().partition(":")
    if form.get("grant_type") != "client_credentials" or (client_id, client_secret) != (CLIENT_ID, CLIENT_SECRET):
        return JSONResponse({"error": "invalid_client"}, 401)
    token = "oauth-" + secrets.token_hex(8)
    _oauth_tokens.add(token)
    return {"access_token": token, "token_type": "Bearer", "expires_in": 3600}


@app.get("/oauth/recurso")
async def oauth_resource(request: Request):
    await _record(request)
    _bearer(request, _oauth_tokens)
    return {"ok": True, "recurso": "protegido"}


@app.post("/form")
async def form(request: Request):
    await _record(request)
    _bearer(request, {TOKEN})
    return {"recibido": dict(await request.form())}


@app.get("/lento")
async def lento(request: Request, segundos: float = 2):
    await _record(request)
    await asyncio.sleep(segundos)
    return {"ok": True}


@app.get("/falla")
async def falla(request: Request, veces: int = 1, clave: str = "x"):
    await _record(request)
    _fails[clave] = _fails.get(clave, 0) + 1
    if _fails[clave] <= veces:
        return JSONResponse({"error": "temporal"}, 503)
    return {"ok": True, "intentos": _fails[clave]}


@app.get("/redirige")
async def redirige(request: Request):
    await _record(request)
    return RedirectResponse("https://example.com/", 302)


@app.get("/eco")
async def eco(request: Request):
    """Devuelve los headers que recibio: para ver que los secretos se tachan en la respuesta."""
    await _record(request)
    return {"headers": {k: v for k, v in request.headers.items() if k.startswith("x-") or k == "authorization"}}


@app.post("/identificar")
async def identificar(request: Request):
    """Para un pre-call: datos de quien llama, unos para el modelo y otros ocultos (assign con hide)."""
    await _record(request)
    return {"status": "single", "name": "María Gómez", "al_dia": True, "record": "Ficha: https://fichas.test/c/1",
            "operator_note": "María Gómez, al día", "sin_asignar": "dato que no pidió ningún assign"}


@app.post("/cobrar")
async def cobrar(request: Request):
    """Para un post-call: registra una sola vez por Idempotency-Key, como tiene que hacer la API del cliente."""
    entry = await _record(request)
    return {"charged": True, "operator_message": f"Cobro registrado ({entry['headers'].get('idempotency-key')})."}


# ---------- medios (imagenes y videos) que devuelven las herramientas ----------

@lru_cache(maxsize=1)
def _media_jpeg_exif() -> bytes:
    from PIL import Image
    img = Image.new("RGB", (80, 40), (200, 30, 30))
    exif = Image.Exif()
    exif[274] = 6              # orientacion: rotar 90 grados al mostrar
    exif[270] = "EXIF secreto"
    out = io.BytesIO()
    img.save(out, "JPEG", exif=exif)
    return out.getvalue()


@lru_cache(maxsize=1)
def _media_png_alpha() -> bytes:
    from PIL import Image
    img = Image.new("RGBA", (60, 30), (10, 120, 220, 128))
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


@lru_cache(maxsize=1)
def _media_pixel_bomb() -> bytes:
    """PNG de 8000x8000 (64 M pixeles): la cabecera alcanza para cortar antes de decodificar."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return len(data).to_bytes(4, "big") + kind + data + (zlib.crc32(kind + data) & 0xffffffff).to_bytes(4, "big")
    header = (8000).to_bytes(4, "big") + (8000).to_bytes(4, "big") + bytes([8, 2, 0, 0, 0])
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"\x00")) + chunk(b"IEND", b"")


@lru_cache(maxsize=4)
def _media_mp4(codec: str = "libx264", audio: bool = True, metadata: bool = True) -> bytes:
    import av
    import numpy as np
    out = io.BytesIO()
    with av.open(out, "w", format="mp4") as container:
        if metadata:
            container.metadata.update({"title": "Video de prueba", "comment": "GPS secreto -34.6,-58.4"})
        video = container.add_stream(codec, rate=10)
        video.width, video.height = 64, 48
        video.pix_fmt = "yuv420p"
        if codec == "libx265":
            video.options = {"x265-params": "log-level=none"}
        sound = None
        if audio:
            sound = container.add_stream("aac", rate=48000)
            sound.layout = "mono"
            sound.bit_rate = 64000
        for i in range(10):
            pixels = np.zeros((48, 64, 3), dtype=np.uint8)
            pixels[:, :, 0] = (i * 20) % 255
            frame = av.VideoFrame.from_ndarray(pixels, format="rgb24").reformat(format="yuv420p")
            frame.pts = i
            frame.time_base = fractions.Fraction(1, 10)
            for packet in video.encode(frame):
                container.mux(packet)
            if sound is not None:
                samples = np.zeros((1, 1024), dtype=np.float32)
                audio_frame = av.AudioFrame.from_ndarray(samples, format="fltp", layout="mono")
                audio_frame.sample_rate = 48000
                audio_frame.pts = i * 1024
                audio_frame.time_base = fractions.Fraction(1, 48000)
                for packet in sound.encode(audio_frame):
                    container.mux(packet)
        for packet in video.encode():
            container.mux(packet)
        if sound is not None:
            for packet in sound.encode():
                container.mux(packet)
    return out.getvalue()


def _media_base(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@app.get("/media/foto")
async def media_foto(request: Request):
    await _record(request)
    return Response(_media_jpeg_exif(), media_type="image/jpeg")


@app.get("/media/alfa")
async def media_alfa(request: Request):
    await _record(request)
    return Response(_media_png_alpha(), media_type="image/png")


@app.get("/media/bomba")
async def media_bomba(request: Request):
    await _record(request)
    return Response(_media_pixel_bomb(), media_type="image/png")


@app.get("/media/video")
async def media_video(request: Request):
    await _record(request)
    return Response(_media_mp4("libx264", True, True), media_type="video/mp4")


@app.get("/media/video_h265")
async def media_video_h265(request: Request):
    await _record(request)
    return Response(_media_mp4("libx265", False, False), media_type="video/mp4")


@app.get("/media/redirige")
async def media_redirige(request: Request):
    await _record(request)
    return RedirectResponse("/media/foto", 302)


@app.get("/media/error")
async def media_error(request: Request):
    await _record(request)
    return JSONResponse({"detail": "texto de la API que no tiene que llegar al modelo"}, 500)


@app.get("/media/lento")
async def media_lento(request: Request, segundos: float = 1):
    await _record(request)
    await asyncio.sleep(segundos)
    return Response(_media_jpeg_exif(), media_type="image/jpeg")


@app.get("/media/grande")
async def media_grande(request: Request):
    await _record(request)
    chunk = b"\x00" * (1024 * 1024)

    async def chunks():
        for _ in range(17):
            yield chunk
    return StreamingResponse(chunks(), media_type="application/octet-stream")


@app.get("/media/items")
async def media_items(request: Request, nombres: str | None = None, urls: str | None = None,
                      tipo: str | None = None):
    """Respuesta con fotos para una herramienta con media: `nombres` (foto,alfa,video,...) o `urls` absolutas."""
    await _record(request)
    base = _media_base(request)
    if urls:
        paths = [u.strip() for u in urls.split(",")]
    else:
        names = [n.strip() for n in (nombres or "foto,alfa").split(",") if n.strip()]
        paths = [f"/media/{n}" for n in names]
    fotos = []
    for i, path in enumerate(paths):
        url = path if path.startswith(("http://", "https://")) else base + path
        item = {"id": f"item-{i + 1}", "archivo": {"url": url}, "descripcion": f"descripcion {i + 1}"}
        if tipo == "video":
            item["tipo"] = "video"
        elif tipo == "imagen":
            item["tipo"] = "imagen"
        elif tipo == "mixto":
            item["tipo"] = "video" if "video" in path else "imagen"
        fotos.append(item)
    return {"fotos": fotos}


@app.get("/media/texto")
async def media_texto(request: Request):
    await _record(request)
    return Response(b"esto no es una imagen ni un video", media_type="text/plain")


@app.get("/media/color/{n}")
async def media_color(n: int, request: Request):
    """Imagen distinta por numero: varias fotos con distinto sha256 en un turno."""
    from PIL import Image

    await _record(request)
    img = Image.new("RGB", (24, 24), ((n * 37) % 256, (n * 71) % 256, (n * 113) % 256))
    out = io.BytesIO()
    img.save(out, "JPEG")
    return Response(out.getvalue(), media_type="image/jpeg")


@app.get("/media/casos/{casos}")
async def media_casos(casos: str, request: Request, tipo: str | None = None):
    """Respuesta con una foto por cada nombre: /media/casos/foto,video,error."""
    await _record(request)
    base = _media_base(request)
    fotos = []
    for i, name in enumerate(n.strip() for n in casos.split(",") if n.strip()):
        item = {"id": f"caso-{i + 1}", "archivo": {"url": f"{base}/media/{name}"},
                "descripcion": f"caso {name}"}
        if tipo == "video":
            item["tipo"] = "video"
        elif tipo == "imagen":
            item["tipo"] = "imagen"
        elif tipo == "mixto":
            item["tipo"] = "video" if name.startswith("video") else "imagen"
        fotos.append(item)
    return {"fotos": fotos}


@app.get("/media/uno")
async def media_uno(request: Request):
    await _record(request)
    base = _media_base(request)
    return {"foto": {"archivo": {"url": base + "/media/foto"}, "descripcion": "Una sola foto"}}


def main() -> None:
    import uvicorn
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
