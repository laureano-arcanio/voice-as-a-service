"""Prepara las capturas de Meta Business Suite antes de Remotion (marketing/VIDEOS.md, README del proyecto).

Dos acciones, igual que en `meta-review-management`:
- `dif`: pixelado 1/14 + gaussiano 10. El texto no se reconstruye. Se usa en todo dato que no se enseña.
- `tap`: se pinta el interior del campo con el color de fondo muestreado y se reescribe un dato de fantasía
  (Estudio Rivadavia SRL y compañía). Se usa solo donde el valor es lo que la escena enseña.
- `mascara`: como `dif`, pero recortado al bloque de texto y con un borde redondeado. Se usa en los registros
  públicos de 12 y 18, que incluyen a terceros: cada fila se lee como un registro tapado a propósito.

Uso:
    python3 preparar.py <carpeta con las capturas originales>      # 01 … 26
Deja:
    public/proyectos/meta-verificacion-empresa/capturas/<n>.png        (limpia, la que usa el video)
    capturas/control/<n>.png                                          (la original con los recuadros dibujados)

Los rectángulos están en px del archivo original (1794 de ancho; alto 1199, 820 o 764 según la ventana) y se
verificaron mirando los control. El código de confirmación de 24 se tapa con seis puntos: el código real no
aparece en ningún archivo del proyecto.
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

RAIZ = Path(__file__).resolve().parent
DEST = RAIZ.parents[2] / "public" / "proyectos" / "meta-verificacion-empresa" / "capturas"
CONTROL = RAIZ / "control"
FUENTE = "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"
TINTA = (28, 30, 33)

# Barra superior (nombre y avatar del portfolio) y logo del cliente: van en todas, también en las atenuadas.
BARRA = ("dif", (176, 14, 384, 66))
LOGO = ("dif", (1708, 14, 1776, 66))

# Regiones por captura. Acción, rect (x0, y0, x1, y1) y, en `tap`, el dato de fantasía que se escribe.
# Los rect están medidos sobre el original (el texto del campo se detecta solo, ver bbox_texto); acá van las
# líneas que se difuminan enteras cuando el dato está dentro de una frase (un teléfono o el nombre de la empresa).
REGIONES = {
    # 01 no se usa en el guion horizontal (el recorrido empieza en 02); se limpia igual.
    "01-business-home.png": [
        ("dif", (386, 21, 576, 50)),          # "Buenas tardes, <persona>"
        ("dif", (34, 91, 196, 133)),          # selector del portfolio
        ("dif", (402, 404, 666, 448)),        # "…portfolio empresarial de <empresa>"
        ("dif", (402, 853, 666, 882)),
        LOGO,
    ],
    "02-ajustes-informacion-negocio.png": [
        BARRA,
        ("dif", (386, 167, 850, 242)),        # nombre del portfolio, identificador y página principal
        ("dif", (387, 345, 440, 366)),        # razón social
        ("dif", (387, 513, 572, 537)),        # sitio web
        ("dif", (387, 735, 730, 759)),        # "Creado por <persona> el …"
        LOGO,
    ],
    "03-centro-seguridad-verificacion.png": [
        BARRA,
        ("dif", (578, 778, 792, 808)),        # "Verificación para <empresa>"
        LOGO,
    ],
    "04-verifica-tu-empresa.png": [
        BARRA,
        ("dif", (626, 495, 773, 521)),        # título del modal "Verifica <empresa>"
        LOGO,
    ],
    "05-selecciona-pais.png": [BARRA, LOGO],
    "06-tipo-de-empresa.png": [BARRA, ("dif", (620, 778, 800, 808)), LOGO],
    "07-empresa-registrada.png": [BARRA, ("dif", (620, 778, 800, 808)), LOGO],
    "08-nombre-empresa.png": [
        BARRA,
        ("tap", (650, 525, 850, 537), "ESTUDIO RIVADAVIA SRL"),
        ("tap", (650, 615, 694, 627), "Estudio Rivadavia"),
        LOGO,
    ],
    "09-direccion.png": [
        BARRA,
        ("tap", (650, 541, 809, 553), "Av. Corrientes 1234"),
        ("tap", (649, 613, 756, 628), "CABA"),
        ("tap", (649, 685, 896, 697), "Ciudad Autónoma de Buenos Aires"),
        ("tap", (649, 757, 867, 769), "Ciudad Autónoma de Buenos Aires", 872),
        ("tap", (897, 752, 952, 773), "1043"),
        LOGO,
    ],
    "10-telefono-y-sitio.png": [
        BARRA,
        ("tap", (756, 527, 843, 539), "11 5555-0000"),
        ("tap", (649, 618, 831, 633), "https://estudiorivadavia.com.ar"),
        LOGO,
    ],
    "11-confirmar-identidad.png": [BARRA, LOGO],
    "12-selecciona-tu-empresa.png": [
        BARRA,
        ("mascara", (628, 492, 1115, 580)),   # los tres registros públicos (incluyen a terceros): máscara por fila
        ("mascara", (628, 586, 1115, 722)),
        ("mascara", (628, 726, 1115, 838)),   # llega al borde de la tarjeta del pie: en la original quedaba una línea
        LOGO,
    ],
    "13-revisa-los-detalles.png": [
        BARRA,
        ("dif", (644, 452, 853, 475)),        # nombre
        ("dif", (644, 528, 1091, 553)),       # dirección
        ("tap", (649, 610, 762, 621), "11 5555-0101"),
        ("dif", (644, 680, 780, 700)),        # identificación fiscal
        LOGO,
    ],
    "14-como-confirmar-conexion.png": [
        BARRA,
        ("dif", (626, 390, 1090, 410)),       # nombre de la empresa, en dos líneas
        ("dif", (626, 412, 706, 432)),
        ("dif", (672, 474, 1100, 508)),       # descripción de la llamada, con el teléfono
        ("dif", (672, 548, 1055, 570)),       # ídem, mensaje de texto
        ("dif", (672, 610, 1100, 632)),       # ídem, WhatsApp
        LOGO,
    ],
    "15-confirma-tu-numero.png": [
        BARRA,
        ("tap", (756, 478, 850, 489), "11 5555-0101"),
        LOGO,
    ],
    "16-codigo-de-confirmacion.png": [
        BARRA,
        ("dif", (911, 388, 1032, 411)),       # teléfono del registro, en la frase
        LOGO,
    ],
    "17-opcion-verificacion-identidad.png": [
        BARRA,
        ("dif", (626, 200, 1090, 221)),       # nombre de la empresa, en dos líneas
        ("dif", (626, 221, 706, 241)),
        ("dif", (672, 284, 1100, 318)),       # descripciones con el teléfono
        ("dif", (672, 357, 1060, 380)),
        ("dif", (672, 422, 1100, 445)),
        LOGO,
    ],
    "18-mi-empresa-no-figura.png": [
        BARRA,
        ("mascara", (628, 310, 1115, 398)),   # los tres registros públicos, enteros
        ("mascara", (628, 402, 1115, 538)),
        ("mascara", (628, 544, 1115, 644)),   # hasta el borde de la tarjeta de "Mi empresa no figura en la lista"
        LOGO,
    ],
    "19-metodos-sin-registro.png": [
        BARRA,
        ("dif", (626, 164, 958, 192)),        # nombre de la empresa, en la frase
        ("dif", (672, 282, 945, 302)),        # correo del dominio
        ("dif", (672, 370, 1100, 408)),       # descripciones con el teléfono
        ("dif", (672, 468, 912, 488)),
        ("dif", (672, 545, 1110, 565)),
        LOGO,
    ],
    "20-subir-documentos.png": [
        BARRA,
        ("dif", (634, 287, 1141, 343)),       # bullets con razón social y domicilio
        LOGO,
    ],
    "21-documento-subido.png": [
        BARRA,
        ("dif", (650, 115, 773, 136)),        # domicilio cortado arriba
        ("tap", (702, 308, 943, 322), "poliza-vigente.pdf"),
        LOGO,
    ],
    "22-confirma-correo.png": [
        BARRA,
        ("tap", (650, 312, 793, 325), "@estudiorivadavia.com.ar"),
        ("tap", (649, 384, 819, 397), "admin@estudiorivadavia.com.ar"),
        LOGO,
    ],
    "23-codigo-por-correo.png": [
        BARRA,
        ("dif", (930, 200, 1150, 225)),       # correo en la frase
        LOGO,
    ],
    "24-codigo-ingresado.png": [
        BARRA,
        ("dif", (930, 172, 1150, 197)),       # correo en la frase
        ("tap", (649, 242, 702, 253), "••••••"),
        LOGO,
    ],
    "25-informacion-enviada.png": [BARRA, LOGO],
    "26-verificacion-en-revision.png": [
        BARRA,
        ("dif", (578, 377, 975, 406)),        # "Verificación para <empresa>"
        LOGO,
    ],
}


def _luma(p):
    return 0.299 * p[0] + 0.587 * p[1] + 0.114 * p[2]


def difuminar(img, rect):
    x0, y0, x1, y1 = rect
    margen = 20
    caja = (max(0, x0 - margen), max(0, y0 - margen), min(img.width, x1 + margen), min(img.height, y1 + margen))
    zona = img.crop(caja)
    # Pixelado 1/8 + gaussiano 12: el texto no se reconstruye (el de meta-review-management, 1/14 + 10, deja un
    # lavado casi blanco sobre el texto gris claro de los campos deshabilitados)
    chico = zona.resize((max(1, zona.width // 8), max(1, zona.height // 8)), Image.BILINEAR)
    zona = chico.resize(zona.size, Image.BILINEAR).filter(ImageFilter.GaussianBlur(12))
    img.paste(zona.crop((x0 - caja[0], y0 - caja[1], x0 - caja[0] + (x1 - x0), y0 - caja[1] + (y1 - y0))), (x0, y0))


def bbox_bloque(img, ventana, umbral=170):
    """Bounding box de todo el texto de la ventana (todas las líneas, también las que quedan cortadas por un borde).

    Se usa para las máscaras: al bloque entero, no a una línea, para que la fila se lea como un registro tapado."""
    x0, y0, x1, y1 = ventana
    zona = img.crop(ventana).convert("L")
    px = zona.load()
    pts = [(x, y) for y in range(zona.height) for x in range(zona.width) if px[x, y] < umbral]
    if not pts:
        return None
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (x0 + min(xs), y0 + min(ys), x0 + max(xs), y0 + max(ys))


def enmascarar(img, ventana, color=(221, 225, 233), radio=6):
    """Máscara por fila: difumina el bloque de texto recortado a su bounding box y lo encierra en un borde
    redondeado. Así la fila se lee como un registro tapado a propósito y no como una mancha suelta; el borde cae
    sobre el texto, que es lo que se mide, y nunca sobre el resto de la UI."""
    b = bbox_bloque(img, ventana)
    if b is None:
        print(f"    mascara {ventana}: sin texto")
        return
    x0, y0 = max(ventana[0], b[0] - 7), max(ventana[1], b[1] - 5)
    x1, y1 = min(ventana[2], b[2] + 7), min(ventana[3], b[3] + 5)
    difuminar(img, (x0, y0, x1, y1))
    ImageDraw.Draw(img).rounded_rectangle([x0, y0, x1, y1], radius=radio, outline=color, width=1)
    print(f"    mascara {ventana} -> {x0},{y0},{x1},{y1}")


def bbox_texto(img, ventana, umbral=170):
    """Bounding box de la línea de texto dentro de la ventana: agrupa las filas con píxeles oscuros y se queda con
    el grupo más cercano al centro (el valor del campo; el rótulo del campo, si entra, queda aparte)."""
    x0, y0, x1, y1 = ventana
    zona = img.crop(ventana).convert("L")
    ancho, alto = zona.size
    px = zona.load()
    filas = [y for y in range(alto) if sum(1 for x in range(ancho) if px[x, y] < umbral) >= 2]
    grupos = []
    for y in filas:
        if grupos and y - grupos[-1][-1] <= 2:
            grupos[-1].append(y)
        else:
            grupos.append([y])
    grupos = [g for g in grupos if len(g) >= 6]
    if not grupos:
        return ventana
    centro = alto / 2
    g = min(grupos, key=lambda g: abs((g[0] + g[-1]) / 2 - centro))
    ys = set(g)
    cols = [x for x in range(ancho) if any(px[x, y] < umbral for y in ys)]
    return (x0 + cols[0], y0 + g[0], x0 + cols[-1] + 1, y0 + g[-1] + 1)


def tapar(img, ventana, texto, hasta=None):
    x0, y0, x1, y1 = bbox_texto(img, ventana)
    # Color de fondo: la mediana de una fila justo arriba y otra justo abajo del texto (fuera de la tinta); de las
    # dos, la más clara. Así el parche queda del color del campo (blanco o gris deshabilitado) y no de la letra.
    def fila(y):
        muestras = [img.getpixel((x, y)) for x in range(x0, x1, 3)]
        return tuple(sorted(c[i] for c in muestras)[len(muestras) // 2] for i in range(3))

    candidatos = [fila(y) for y in (y0 - 3, y0 - 2, y1 + 2, y1 + 3)]
    fondo = max(candidatos, key=_luma)
    ImageDraw.Draw(img).rectangle([x0 - 3, y0 - 4, x1 + 3, y1 + 4], fill=fondo)
    fuente = ImageFont.truetype(FUENTE, 18)
    d = ImageDraw.Draw(img)
    caja = d.textbbox((0, 0), texto, font=fuente)
    alto = caja[3] - caja[1]
    dy = (y0 + y1) / 2 - alto / 2 - caja[1]
    # `hasta` corta el valor en el borde del campo, como lo corta Meta (ciudad y provincia son largos)
    if hasta and x0 + caja[2] > hasta:
        ancho = hasta - x0
        parche = Image.new("RGB", (int(caja[2]) + 4, int(alto) + 8), fondo)
        ImageDraw.Draw(parche).text((0, 4 - caja[1]), texto, font=fuente, fill=TINTA)
        img.paste(parche.crop((0, 0, ancho, parche.height)), (x0, int(dy + caja[1]) - 4))
    else:
        d.text((x0, dy), texto, font=fuente, fill=TINTA)
    print(f"    tapar {ventana} -> {x0},{y0},{x1},{y1}  «{texto}»")


def control(img, nombre):
    """La original con los recuadros: rojo = difuminar, azul = tapar. Sirve para ajustar antes de generar."""
    c = img.copy()
    d = ImageDraw.Draw(c)
    f = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 11)
    for x in range(100, c.width, 100):
        d.line([(x, 0), (x, c.height)], fill=(255, 205, 205), width=1)
        d.text((x + 2, 2), str(x), fill=(190, 60, 60), font=f)
    for y in range(100, c.height, 100):
        d.line([(0, y), (c.width, y)], fill=(205, 205, 255), width=1)
        d.text((2, y + 1), str(y), fill=(60, 60, 190), font=f)
    for accion, rect, *resto in REGIONES[nombre]:
        if accion == "dif":
            d.rectangle(rect, outline=(210, 40, 40), width=2)
        elif accion == "mascara":
            d.rectangle(rect, outline=(30, 140, 70), width=1)
            b = bbox_bloque(img, rect)
            if b:
                d.rectangle(b, outline=(30, 140, 70), width=2)
        else:
            d.rectangle(rect, outline=(30, 80, 220), width=1)
            d.rectangle(bbox_texto(img, rect), outline=(30, 80, 220), width=2)
    c.save(CONTROL / nombre, optimize=True)


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    src = Path(sys.argv[1])
    DEST.mkdir(parents=True, exist_ok=True)
    CONTROL.mkdir(parents=True, exist_ok=True)
    for nombre, regiones in REGIONES.items():
        original = Image.open(src / nombre).convert("RGB")
        control(original, nombre)
        img = original.copy()
        for accion, rect, *resto in regiones:
            if accion == "dif":
                difuminar(img, rect)
            elif accion == "mascara":
                enmascarar(img, rect)
            else:
                tapar(img, rect, *resto)
        img.save(DEST / nombre, optimize=True)
        print(f"{nombre}  {original.size[0]}x{original.size[1]}  {len(regiones)} regiones")
    print(f"\nlimpias en {DEST}\ncontrol en {CONTROL}")


if __name__ == "__main__":
    main()
