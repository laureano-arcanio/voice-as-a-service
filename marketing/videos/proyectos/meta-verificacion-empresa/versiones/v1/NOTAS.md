Estado: borrador

# Verificación de la empresa en Meta v1

## Pedido

> Necesito el GUION de un video tutorial sobre cómo verificar el porfolio empresarial de Meta para poder usar
> plantillas de WhatsApp y recibir llamadas (…) 26 capturas reales del recorrido completo (…) Entrega dos guiones:
> a) largo 16:9 de 3-4 minutos; b) corte vertical 9:16 de 60-90 segundos (…) Las capturas tienen datos reales de un
> cliente: hay que sacarlos del video, con difuminado y/o datos de fantasía, con los recuadros por escena.

Aprobado el guion, esta versión implementa y renderiza **solo el horizontal** (`meta-verificacion-empresa`, 16:9,
1920 × 1080, 30 fps). El vertical queda para una versión y un proyecto aparte.

## Qué es

Tutorial de 23 escenas con las capturas reales de Meta Business Suite del 25-nov-2026, la locución de `paula` y
música propia. 1920 × 1080, 30 fps, 6.459 cuadros, 215,3 s, 26,4 MB, −16,1 LUFS. Re-renderizada el 25-nov-2026
con la pasada de revisión de los planos y una tercera pasada de privacidad y encuadres (ver "Controles"). Cierra en
la verificación: no ofrece activar el número ni las llamadas (eso va en otro video, y se aclara en una línea al pie).

Archivos: `versiones/v1/meta-verificacion-empresa-v1.mp4`, el código en `src/` (`timeline.ts`, `Video.tsx`,
`pantalla.tsx`, `escenas.tsx`, `placas.tsx`), el guion en `guion.json` y `README.md`, la locución en
`public/proyectos/meta-verificacion-empresa/vo/`, las capturas limpias en `.../capturas/` y
`capturas/preparar.py` con sus `control/`.

| # | Escena | Capturas | Duración | Locución |
|---|---|---|---|---|
| 1 | `intro` | — | 12,0 s | Para usar plantillas de WhatsApp y recibir llamadas al número, Meta te pide verificar tu empresa. Es gratis y se hace una sola vez. Te muestro el recorrido completo. |
| 2 | `porque` | — | 12,0 s | Sin verificar, el número queda en el primer nivel: doscientas cincuenta conversaciones por día, y no puede recibir llamadas de WhatsApp. Al verificar, el nivel sube a dos mil y las llamadas se habilitan. |
| 3 | `requisitos` | — | 14,5 s | Antes de arrancar necesitás tres cosas: administrador del portfolio con control total, la razón social igual que en el documento y un correo del dominio de la empresa. La mayoría de los rechazos son por un dato que no coincide. |
| 4 | `recorrido` | — | 11,0 s | Son cinco pasos… Si el teléfono del registro no sirve, hay un camino alternativo. |
| 5 | `donde` | 02 | 10,0 s | El estado está en Configuración, Información del negocio… Ver detalles. |
| 6 | `centro` | 03 | 8,1 s | Te lleva al Centro de seguridad… Iniciar verificación. |
| 7 | `empezar` | 04 | 8,0 s | Meta te muestra tres pasos… Tocás Empezar. |
| 8 | `pais` | 05 · 06 · 07 | 10,2 s | Elegís el país, el tipo de empresa y si está registrada… |
| 9 | `razon` | 08 | 9,5 s | La razón social exactamente como en el papel… nombre alternativo. |
| 10 | `direccion` | 09 | 6,8 s | La dirección, igual que en el documento… |
| 11 | `contacto` | 10 · 11 | 10,0 s | Un teléfono donde recibir un código y el sitio… no sos un robot. |
| 12 | `registro` | 12 | 8,0 s | Meta busca tu empresa en los registros públicos… |
| 13 | `detalles` | 13 | 7,0 s | El teléfono del registro y no te deja editarlo. |
| 14 | `telefono` | 14 · 15 | 5,2 s | Ojo con esto: el código va a ese número, no al que cargaste vos. |
| 15 | `no-llega` | 16 | 5,2 s | Si está dado de baja, no llega nunca… |
| 16 | `atras` | 13 · 18 | 8,5 s | Volvés atrás y elegís Mi empresa no figura en la lista… |
| 17 | `metodos` | 19 | 10,0 s | El correo es el recomendado… |
| 18 | `documentos` | 20 · 21 | 11,0 s | Subís un documento fiscal vigente… la póliza, que incluye la dirección. |
| 19 | `correo` | 22 · 23 | 8,5 s | Un código de seis dígitos… no se comparte con nadie. |
| 20 | `vencimientos` | — | 11,5 s | Dos cosas vencen y frenan el trámite… |
| 21 | `enviado` | 24 · 25 | 7,7 s | Lo cargás y listo: Información enviada… |
| 22 | `revision` | 26 | 11,0 s | El estado queda En revisión… si rechaza, dice qué dato corregir. |
| 23 | `cierre` | — | 10,2 s | Queda en revisión… La activación del número y de las llamadas va en otro video. |

La locución completa, palabra por palabra, está en `guion.json`; el guion aprobado, escena por escena, en el README.

## Locución

- `paula`, 23 líneas, **177,1 s** de voz. `make video-voces TOMAS=2` contra el TTS de server2 por el túnel
  (`TTS_URL=http://127.0.0.1:18103/v1`, `STT_URL=http://127.0.0.1:18102/v1`): no se levantó ningún modelo en este
  host.
- Fidelidad del STT: 20 líneas en 0,99–1,00. **`v02` quedó en 0,90 y `v20` en 0,96** por una sola razón: el STT
  escribe los números en dígitos ("250", "2.000", "60") y el texto los tiene en palabras. Se regeneraron las dos
  (3 tomas más) y el resultado es idéntico; el resto de la frase coincide palabra por palabra, así que se aceptan.
  `v21` también había quedado en 0,95 por "14"; regenerada, 1,00.
- `ganancia_db: -1.0` (se ajusta con el LUFS medido en la mezcla). Sin `velocidad`: un tutorial no se acelera.
- Grafías normales, como pide VIDEOS.md. A confirmar de oído: `CUIT` (el STT oye "quit"), `portfolio`, `WhatsApp`,
  `ARCA` (va solo en pantalla, no se dice).

## Capturas

- Las 26 originales de `scratch/meta-verificacion-favio/` se limpian con `capturas/preparar.py`, que deja las copias
  en `public/proyectos/meta-verificacion-empresa/capturas/` y un `control/<captura>.png` con los recuadros
  dibujados. Los 26 control se revisaron antes del render.
- **Ningún dato real del cliente queda legible**: nombre de la persona y del portfolio, razón social, CUIT,
  domicilio, teléfonos, sitio, correo y el nombre del archivo están tapados con datos de fantasía (donde el valor es
  lo que se enseña) o difuminados (el resto). El logo del cliente y el nombre en la barra van difuminados en las 26.
- **El código de confirmación no se ve en ninguna captura**: en 24 el campo se tapa y se dibujan seis puntos.
- Los tres registros públicos de 12 y 18 se difuminan enteros porque incluyen a terceros.
- En 14, 17 y 19 se difumina la línea entera donde está el teléfono o el nombre de la empresa, no el token: con los
  rects aproximados, recortar solo el número dejaba letras sueltas.

## Controles

- `npx tsc --noEmit` sin errores.
- **Cuadros por escena** (`npx remotion still`) mirados uno por uno, dos vueltas: títulos, aros, rótulos, atenuado y
  los `control/` de las 26 capturas. Se corrigieron:
  - recuadros que dejaban restos de letras: `Verificación para FAVIO` en 03, 06 y 07 y en 26 (el rect cortaba en la
    "O"), y el teléfono de 16, que perdía los dos primeros dígitos;
  - el cruce de tomas que superponía dos modales durante 5 cuadros (documentos, correo, enviado, atras, telefono):
    faltaba el fundido de salida;
  - la tarjeta del título, que con 900 px y después con 730 tapaba el borde izquierdo del modal y la flecha de
    volver: quedó en 640 px;
  - el rótulo `No se edita` de `detalles`, que apuntaba al vacío;
  - el aro de `enviado` sobre el párrafo de los dos días, que encerraba tres líneas de texto: se sacó (lo dice la
    bajada).
- **Pasada de revisión de los planos (25-nov-2026, sobre el render v1)**, con un cuadro por toma mirados uno por
  uno a 0,5× y, en los casos dudosos, al 100 %. Regla: lo que la locución está diciendo se lee sin esfuerzo.
  - `donde` (5, captura 02): la cámara terminaba en 1,35× con el borde izquierdo sobre la columna de rótulos y
    cortaba "Razón social de la empresa" y "Teléfono de la empresa" a media letra, y el velo al 62 % lavaba el
    conjunto. Ahora termina en 1,30× `(372, 185)–(1752, 961)`: el borde cae en el margen de la página, entran los
    cinco rótulos enteros y el velo baja a 45 %; el encabezado "Información de la empresa" ya no queda debajo de
    la tarjeta del título. El rótulo `Ver detalles → estado de verificación` se reubicó para seguir apuntando a la
    fila del estado.
  - `atras` (16): **sale la captura 17**, donde "Verificación de identidad" aparecía elegida y con el aro,
    justo el método que el video no recomienda. La vuelta atrás se cuenta con la 13 (el modal de los datos, con el
    teléfono del registro a la vista) y un rótulo `Volver atrás` sobre el botón `Atrás`, y después la 18 con la
    opción "Mi empresa no figura en la lista" elegida; las dos tomas están más cerca (1,43× y 1,36–1,44×) que
    antes, así que se leen el botón y la opción.
  - `revision` (22, captura 26): la cámara se quedaba en 1,32× con la tarjeta del título encima del encabezado de
    la captura ("Who's required to turn on Passkeys") y el estado chico dentro de una página lavada. Ahora la
    cámara va en 3 s de la página entera a 1,88× sobre el bloque de verificación: el título "Verificación de la
    empresa", el nombre de la empresa (difuminado) y la fila "En revisión" quedan grandes, con el velo al 40 % y
    la tarjeta del título —angosta, 440 px— sobre el margen izquierdo de la captura.
  - **Aros y cruz que tachaban texto**: `no-llega` (la cruz de 16 arrancaba en el medio de la frase y ahora va
    solo sobre el teléfono difuminado), `contacto` (el aro cortaba el título del diálogo de reCAPTCHA),
    `telefono` (el aro cortaba "Verificación de identidad" y dejaba afuera los radios), `metodos` (el aro corría
    sobre la bajada de la opción de correo: ahora encierra la opción entera), `documentos` (el aro cortaba el
    "Sí") y `correo` (el aro cortaba "¿No has recibido un correo electrónico?").
  - **`registro` (12)**: el foco y el aro apuntaban al contador "6 resultados"; ahora el foco llega hasta el
    tercer registro y el aro marca el radio del registro elegido, que es lo que la locución señala.
  - **`pais` (8)**: las píldoras de la derecha se montaban sobre el modal y en la toma de "Registrada" tapaban el
    radio de la opción; la cámara de las tomas 1 y 3 se corrió a la izquierda para que el modal termine antes.
  - Queda como observación, sin tocar: **varios aros caen unos píxeles adentro de los campos de Meta** (`razon`,
    `direccion`, `telefono` toma 2, `detalles`, `contacto` toma 1, `correo` toma 1, `enviado` toma 1), y como el
    campo enfocado ya trae su borde azul se ven dos rectángulos. El dato se lee; si molesta, el arreglo es darle a
    cada aro el rect exacto del campo (o un margen propio) y volver a renderizar.
- **Tercera pasada (25-nov-2026, sobre el render v1)**, a partir de un cuadro a 142,5 s:
  - **Fuga de un dato de un tercero en `atras`**: arriba de la tarjeta "Mi empresa no figura en la lista" asomaba
    la última línea del tercer registro de la 18 (`…EOTTI, FAVIO`), fuera del difuminado (el rect terminaba en
    640 y la línea estaba en 641–642), y caía dentro del foco de la toma, así que se veía nítida. En la 12 pasaba
    lo mismo con la línea "Identificación fiscal" (810–818) y el arranque de la siguiente (826–827).
  - **Arreglo en la captura, no en el encuadre**: nueva acción `mascara` en `capturas/preparar.py` y regeneración
    de las 26 capturas. En 12 y 18 los tres registros van con una máscara por fila: el bloque de texto se detecta
    por su tinta, se difumina recortado a ese recuadro y se encierra en un borde redondeado; la tercera llega
    hasta el borde de la tarjeta del pie (12: 734–832; 18: 549–644). Además de tapar la fuga, las filas se leen
    como registros tapados a propósito y no como tres manchas grises sueltas.
  - **Revisión de los bordes del encuadre**: un cuadro por escena (24 en total, a 0,5× y los dudosos al 100 %).
    Ningún texto del recorrido (modales, títulos, campos) queda cortado por el borde. Lo que asoma cortado es el
    texto de la página de fondo de Meta detrás de los modales, que va con el velo blanco del 62 % y no es dato de
    nadie: se deja así a propósito (es el contexto que pide la propuesta visual).
  - `npx tsc --noEmit` sin errores y re-render de v1: 215,3 s, 26,4 MB y −16,1 LUFS (ffprobe + ebur128); el
    audio no cambió (no se volvió a transcribir).
- **Dónde mirar lo corregido** en el MP4: `donde` 48,3–58,3 s (el encuadre final, desde los 50 s); `atras`
  136,3–144,8 s (`Volver atrás` sobre el botón `Atrás` 136,3–139,9 s; la opción elegida 139,9–144,8 s; el cuadro
  de 142,5 s sin la línea del tercero); `revision`
  193,5–204,5 s (el zoom al bloque termina en 196,5 s y queda quieto hasta el corte).
- **`make video-revisar` del render** (`--tramos` en los cortes de las escenas corregidas —48,3 / 58,3 / 136,3 /
  144,8 / 193,5 / 204,5— y una pasada completa con tramos largos en el pase anterior; el audio no cambió):
  - duración 215,3 s (6.459 cuadros); volumen integrado **−16,1 LUFS** (referencia −16 ± 1,5);
  - la locución se transcribió entera: las 23 líneas completas, sin frases cortadas ni voces que se pisen. El STT
    escribe los números en dígitos ("250", "2.000", "6", "14", "60") y "CUIT" como "quit", que es lo esperado.
    El STT de este video es el de server2 por el túnel: `STT_URL=http://127.0.0.1:18102/v1 make video-revisar …`
    (sin la variable apunta al 8102 local y falla);
  - las hojas de cuadros (una cada 2 s) se miraron enteras.

## Desvíos respecto del guion aprobado

- **Duración:** 215,3 s (3:35,3), 2 s menos que los 3:37,5 estimados. Las duraciones de cada escena salieron de los WAV.
- **La tarjeta del título mide 640 px** en vez de "máximo 900": con 900 tapaba el centro de los modales de 820 y
  764 px de alto, que quedan casi a lo ancho del cuadro; con 730 todavía tapaba el borde izquierdo de los modales.
  En `revision` (22) mide **440 px**: con 640, en el zoom al bloque de verificación, se montaba sobre la captura.
- **El atenuado del resto es un velo blanco al 62 %**: sobre los modales blancos no cambia el fondo, pero apaga el
  texto que queda fuera del foco. No se agregó ningún otro recurso (no hay recortes ni máscaras oscuras). Dos
  escenas lo bajan porque el velo tapaba el dato: `donde` (5) al 45 % (los rótulos de la página tienen que leerse)
  y `revision` (22) al 40 % (el estado es el remate del video).
- **`empezar` (7) no lleva atenuado**: el modal de bienvenida es todo el contenido; se marcan los tres pasos con
  píldoras a la derecha en vez de rótulos sobre cada ítem, para no tapar el texto del modal.
- **`telefono` (14) no lleva aro sobre la frase**: la frase con el teléfono ya está difuminada, así que el aro está
  sobre los tres métodos (llamada, SMS y WhatsApp), que es lo que la escena quiere mostrar.
- **`atras` (16) no usa la captura 17** (`17-opcion-verificacion-identidad.png`): en esa pantalla "Verificación de
  identidad" aparece elegida y con el foco, y el video enseña el camino por correo, no el de subir documentos. La
  vuelta atrás se cuenta con la 13, el botón `Atrás` rotulado (`Volver atrás`), y la 18 con la opción elegida. La
  17 queda preparada en `public/proyectos/…/capturas/` pero ningún plano la usa.
- **`contacto` (11) no encierra el botón `Siguiente`**: en la captura está deshabilitado (gris) y un aro de acento
  sobre un botón apagado confunde.
- Se agregó un rótulo `No se edita` en `detalles` (13) y una bajada `Ver detalles → estado de verificación` en
  `donde` (5), que no estaban en el guion: el aro solo no alcanzaba para leer la pantalla sin sonido.
- **`pais` (8) y `empezar` (7) usan píldoras a la derecha** (`Argentina`, `Sociedad unipersonal`, `Registrada`;
  `1 · Datos`, `2 · Conexión`, `3 · Documentos`) en vez de rótulos sobre cada control: los ítems del modal son
  chicos y un rótulo encima tapaba el texto del propio ítem.
- **Las capturas de página completa (02, 03, 26) entran ajustadas** (z 0,84–0,95) y después la cámara se acerca;
  las de modal cubren el cuadro. Nunca se ve la captura entera más de 2 s, salvo en `centro` (3) y `revision` (22),
  donde el recorrido del ojo es el punto.

## A revisar antes de mostrarlo afuera

- **Los aros que caen adentro de los campos de Meta** (`razon`, `direccion`, `telefono` toma 2, `detalles`,
  `contacto` toma 1, `correo` toma 1, `enviado` toma 1): se ven dos rectángulos azules, el del campo y el del aro.
  No tapa ningún dato; si molesta, se ajusta el rect de cada aro y se vuelve a renderizar (ver "Controles").

- **Las llamadas de WhatsApp por SIP están en producción con el número de Atentina**, no con un número de cliente:
  el video las menciona como motivo del trámite (escenas 1 y 2), pero conviene confirmar que se pueden ofrecer así.
- **"El nivel sube a dos mil"**: es el tramo que documenta el checklist y el que piden las llamadas; Meta lo ajusta
  por volumen y calidad. El video no promete más que eso.
- **"Dos días hábiles"** es lo que dice la pantalla; el máximo publicado por Meta es de catorce. Se dicen los dos.
- **El canal del cierre es el WhatsApp de Atentina (351 700-2592)**: si para los clientes el canal es otro, se
  cambia antes de publicar.
- **La UI de Meta cambia.** Si el recorrido se vuelve a capturar, hay que rehacer los rects de privacidad, los focos
  y los aros: todos están en px de la captura del 25-nov-2026.
- **Los datos de fantasía son inventados** (Estudio Rivadavia SRL, CUIT 30-12345678-9, 11 5555-0000/0101,
  estudiorivadavia.com.ar). El CUIT no es válido y el 5555 no existe.
- **`make video-musica` falla en este host** (`ModuleNotFoundError: numpy`): la música se generó con el venv del
  repo (`../../.venv/bin/python scripts/musica.py`). Si el target tiene que andar, le falta el intérprete.
