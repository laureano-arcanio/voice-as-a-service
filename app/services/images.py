"""Codificacion de las imagenes de los activos publicos (link para llamar y chat web).

Se recorta al cuadrado, se achica a IMAGE_SIZE px y se recodifica (PNG si tiene transparencia, si no
JPEG): no queda nada del archivo original. `encode_square` la usan `call_links.py` y `web_widgets.py`.
"""
import io

from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import Invalid

# Imagen: lo que se acepta y como se guarda.
IMAGE_MAX_BYTES = 5 * 1024 * 1024    # el mismo de app/api/http.py (BodyLimitMiddleware)
IMAGE_MAX_PIXELS = 40_000_000     # antes de decodificar: corta las "bombas" de descompresion
IMAGE_FORMATS = {"PNG", "JPEG", "WEBP"}
IMAGE_SIZE = 512
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg"}


def encode_square(data: bytes) -> tuple[bytes, str]:
    """Recorte cuadrado al centro, hasta IMAGE_SIZE px, recodificada. Devuelve (bytes, extension)."""
    if len(data) > IMAGE_MAX_BYTES:
        raise Invalid("La imagen pasa de 5 MB", "image_too_large")
    try:
        with Image.open(io.BytesIO(data)) as img:
            if img.format not in IMAGE_FORMATS:
                raise Invalid("La imagen tiene que ser PNG, JPG o WebP", "image_format")
            if img.width * img.height > IMAGE_MAX_PIXELS:
                raise Invalid("La imagen es demasiado grande", "image_too_large")
            img = ImageOps.exif_transpose(img)
            side = min(IMAGE_SIZE, img.width, img.height)
            alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info
            img = ImageOps.fit(img.convert("RGBA" if alpha else "RGB"), (side, side), Image.Resampling.LANCZOS)
            out = io.BytesIO()
            if alpha:
                img.save(out, "PNG", optimize=True)
                return out.getvalue(), ".png"
            img.save(out, "JPEG", quality=88, progressive=True)
            return out.getvalue(), ".jpg"
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError, ValueError):
        raise Invalid("No pudimos leer la imagen. Probá con un PNG o JPG.", "image_invalid") from None
