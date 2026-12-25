"""Arranque del puente: `python -m app.wa_qr_media` (servicio wa-qr-media del compose)."""
import logging
import os

from aiohttp import web

from app.wa_qr_media.server import make_app

PORT = 8092

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if not os.environ.get("LIVEKIT_URL"):
        raise SystemExit("wa-qr-media: falta LIVEKIT_URL; el puente no arranca sin el LiveKit al que puede entrar")
    # Sin app.config: el puente no lee .env ni base; solo estas dos variables.
    web.run_app(
        make_app(os.environ.get("WA_QR_MEDIA_TOKEN", ""), os.environ["LIVEKIT_URL"]),
        host="0.0.0.0", port=PORT, shutdown_timeout=15, print=None,
    )
