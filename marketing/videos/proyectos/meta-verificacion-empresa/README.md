# Verificación de la empresa en Meta (tutorial para clientes)

Tutorial paso a paso, con capturas reales, para que un cliente verifique su empresa en Meta Business Suite y
pueda recibir llamadas de WhatsApp y usar plantillas con volumen. El video termina en la verificación: la
activación del número y de las llamadas va en un video aparte. Dos guiones: horizontal 16:9 de ~3 min 37 s y un
corte vertical 9:16 de ~1 min 23 s derivado del largo.

**Estado: v1 renderizada (borrador).** Guion aprobado; el horizontal está implementado y renderizado, el
corte vertical todavía no.

## Pedido

> Necesito el GUION (no el render todavía) de un video tutorial sobre cómo verificar el porfolio empresarial de
> Meta para poder usar plantillas de WhatsApp y recibir llamadas. Seguí marketing/VIDEOS.md y las guías de marca
> del proyecto. (…) 26 capturas reales del recorrido completo (…) Entrega dos guiones: a) largo 16:9 de 3-4
> minutos; b) corte vertical 9:16 de 60-90 segundos derivado del largo. Para cada escena: número, captura,
> duración, locución palabra por palabra, texto en pantalla y foco visual. Las capturas tienen datos reales de un
> cliente: hay que sacarlos del video (blur y/o datos de fantasía), con los recuadros por escena.

## Público, mensaje y formato

- **Público:** cliente de Atentina que tiene que verificarse para habilitar las llamadas de WhatsApp de su
  número y trabajar las plantillas con volumen. No sabe qué es el portfolio ni dónde está el trámite.
- **Mensaje:** la verificación es un trámite gratis de una sola vez, lo hace el cliente desde su portfolio, y si
  el teléfono del registro público está dado de baja hay un camino alternativo por documentos y correo.
- **Formato largo:** 1920 × 1080, 30 fps, ~3 min 37 s, 23 escenas. Locución `paula`, música propia.
- **Formato vertical:** 1080 × 1920, 30 fps, ~1 min 23 s, 10 escenas, subtítulos quemados (se mira sin sonido).
- **Tono:** tutorial, voseo, frases cortas, sin jerga de marketing. Los pasos se numeran (`PASO 2 DE 5`) para
  que el cliente pueda seguirlos aunque pause el video.

## Decisiones

- **Una sola voz (`paula`) en los dos formatos.** Es un instructivo: cambiar de voz línea por línea distrae y
  el tutorial ya tiene mucho estímulo visual. `gonzalo` queda como opción si el usuario quiere un remate
  editorial en el cierre.
- **Sin cursor animado.** No es una grabación de pantalla: es un tutorial con capturas. Cada control se marca
  con un aro de acento que pulsa y un rótulo con flecha. (En `meta-review-management` el cursor era necesario
  porque el revisor de Meta tenía que ver una grabación real; acá no.)
- **La UI de Meta se muestra tal cual, sin chrome inventado** (nada de barra de navegador falsa). La marca
  entra por los títulos, los rótulos y las placas de apertura y cierre.
- **Se enseña el caso real del teléfono dado de baja**, no se lo evita: es el motivo por el que la mayoría de
  los clientes se traba (el registro de ARCA trae un número que ya no existe y Meta no deja editarlo).
- **El video termina en la verificación.** Lo que se hace después con el número (activarlo, prender las llamadas,
  probar) va en otro video y no se ofrece acá; las llamadas aparecen solo como el motivo por el que el cliente
  hace el trámite.
- **El código de confirmación no se muestra ni se dicta.** Se tapa con seis puntos y la locución solo dice que
  llega, que no se comparte y que vence a los sesenta minutos.
- **Los números de la locución van en palabras** ("doscientas cincuenta", "dos mil", "catorce"), como pide
  VIDEOS.md; en pantalla van en mono con punto de miles (`250`, `2.000`).

## Datos de fantasía

Reemplazan a los datos del cliente en la locución, en los títulos y en los campos que se reescriben sobre la
captura. Todos son inventados; el CUIT no es válido y el teléfono usa el prefijo 5555.

| Dato | Valor ficticio |
|---|---|
| Razón social | `ESTUDIO RIVADAVIA SRL` |
| Nombre alternativo (nombre de fantasía) | `Estudio Rivadavia` |
| CUIT | `30-12345678-9` |
| Domicilio | `Av. Corrientes 1234, Piso 3` · `CABA` · `CP 1043` |
| Teléfono del portfolio (recibe códigos) | `11 5555-0000` |
| Teléfono del registro público (dado de baja) | `11 5555-0101` |
| Sitio | `https://estudiorivadavia.com.ar` |
| Correo | `admin@estudiorivadavia.com.ar` |
| Archivo subido | `poliza-vigente.pdf` |

**Por qué dos teléfonos:** el caso que enseña el video es que el número del registro público no es el que
cargó el cliente. Con dos números distintos se entiende de un vistazo; el 5555 deja claro que ninguno existe.

**Por qué el correo es del dominio del sitio:** Meta pide un correo asociado a la empresa y la pantalla
precarga el dominio del portfolio. Que el ejemplo sea coherente (`estudiorivadavia.com.ar` en el sitio y en el
correo) es justamente lo que el video quiere enseñar.

## Guion largo (16:9)

Mapa para `timeline.ts`. La duración de cada escena es una estimación a 17,1 car/s (`paula`) más aire; se
ajusta con las duraciones reales de los WAV en `make video-voces`.

| # | Escena | Capturas | Dur. | Paso |
|---|---|---|---|---|
| 1 | `intro` | — | 10,5 s | — |
| 2 | `porque` | — (placa) | 13,0 s | — |
| 3 | `requisitos` | — (placa) | 15,0 s | — |
| 4 | `recorrido` | — (placa) | 11,0 s | — |
| 5 | `donde` | 02 | 10,0 s | 1 de 5 |
| 6 | `centro` | 03 | 8,0 s | 1 de 5 |
| 7 | `empezar` | 04 | 7,5 s | 1 de 5 |
| 8 | `pais` | 05, 06, 07 | 10,0 s | 2 de 5 |
| 9 | `razon` | 08 | 9,0 s | 2 de 5 |
| 10 | `direccion` | 09 | 7,0 s | 2 de 5 |
| 11 | `contacto` | 10, 11 | 10,0 s | 2 de 5 |
| 12 | `registro` | 12 | 8,0 s | 3 de 5 |
| 13 | `detalles` | 13 | 7,0 s | 3 de 5 |
| 14 | `telefono` | 14, 15 | 6,5 s | 3 de 5 |
| 15 | `no-llega` | 16 | 7,0 s | 3 de 5 |
| 16 | `atras` | 13, 18 | 8,5 s | 3 de 5 |
| 17 | `metodos` | 19 | 10,0 s | 3 de 5 |
| 18 | `documentos` | 20, 21 | 11,0 s | 4 de 5 |
| 19 | `correo` | 22, 23 | 8,5 s | 4 de 5 |
| 20 | `vencimientos` | — (placa) | 10,5 s | 4 de 5 |
| 21 | `enviado` | 24, 25 | 8,0 s | 5 de 5 |
| 22 | `revision` | 26 | 11,0 s | 5 de 5 |
| 23 | `cierre` | — (placa) | 10,5 s | — |
| | **Total** | | **3:37,5** | |

### 1 · `intro` — 10,5 s

- **Captura:** ninguna. Placa blanca (`C.bg`), logo oscuro `marca/atentina-logo.svg`, frase en `ink`.
- **Locución (v1):** «Para usar plantillas de WhatsApp y recibir llamadas al número, Meta te pide verificar tu
  empresa. Es gratis y se hace una sola vez. Te muestro el recorrido completo.»
- **En pantalla:** rótulo mono `TUTORIAL PARA CLIENTES`; título "Verificar tu empresa en Meta, **paso a
  paso.**"; abajo, chico: `Plantillas de WhatsApp · Llamadas al número`.
- **Foco:** el título entra con `useIn` (0,55 s) y el remate en `accent` aparece después; el logo ya está.
- **Privacidad:** —

### 2 · `porque` — 13,0 s

- **Captura:** ninguna. Placa de marca: dos tarjetas enfrentadas sobre `bg` con grilla de puntos.
- **Locución (v2):** «Sin verificar, el número queda en el primer nivel: doscientas cincuenta conversaciones
  por día, y no puede recibir llamadas de WhatsApp. Al verificar, el nivel sube a dos mil y las llamadas se
  habilitan.»
- **En pantalla:** rótulo `PARA QUÉ SIRVE`; título "Sin verificar, el número queda **en 250 por día.**"
  Tarjeta izquierda (gris): `SIN VERIFICAR` · `250` · `conversaciones por día` · `sin llamadas de WhatsApp`.
  Tarjeta derecha (acento): `VERIFICADA` · `2.000` · `conversaciones por día` · `llamadas y más volumen`.
  Pie en mono: `niveles de mensajería de Meta`.
- **Foco:** la tarjeta izquierda entra primero; al decir "al verificar" la derecha crece y toma el acento. Los
  números en mono 96 px, `tabular-nums`.
- **Privacidad:** —

### 3 · `requisitos` — 15,0 s

- **Captura:** ninguna. Placa con lista de tres ítems y una nota al pie.
- **Locución (v3):** «Antes de arrancar necesitás tres cosas: ser administrador del portfolio con control
  total, la razón social igual que en el documento, y un correo del dominio de la empresa. La mayoría de los
  rechazos son por un dato que no coincide.»
- **En pantalla:** rótulo `ANTES DE EMPEZAR`; título "Tres datos, **exactos.**" Lista: `01` Administrador del
  portfolio con control total · `02` Razón social como en el documento · `03` Correo del dominio de la empresa.
  Nota: "La mayoría de los rechazos es **por un dato que no coincide.**" Pie chico: `portfolio = la cuenta de
  empresa de Meta`.
- **Foco:** los tres ítems entran escalonados (0,12 s entre cada uno) con `usePop`; la nota aparece última.
- **Privacidad:** —

### 4 · `recorrido` — 11,0 s

- **Captura:** ninguna. Placa con cinco nodos numerados y una rama punteada.
- **Locución (v4):** «Son cinco pasos: entrar, cargar los datos, elegir el registro, subir los documentos y
  esperar la revisión. Si el teléfono del registro no sirve, hay un camino alternativo.»
- **En pantalla:** rótulo `EL RECORRIDO`; título "Cinco pasos y **un atajo.**" Nodos: `1 Entrar` ·
  `2 Tus datos` · `3 El registro` · `4 Documentos y correo` · `5 La revisión`. Rama punteada desde el 3 hasta
  el 4 con la etiqueta "si el teléfono no sirve".
- **Foco:** el recorrido se dibuja con `Link` (curva punteada que corre); la rama alternativa aparece al final,
  en `warn`, con el nodo 4 tomando el acento.
- **Privacidad:** —

### 5 · `donde` — 10,0 s (PASO 1)

- **Captura:** `02-ajustes-informacion-negocio.png`.
- **Locución (v5):** «El estado está en Configuración, Información del negocio. Si dice sin verificar, entrá
  por Ver detalles, en Estado de verificación de la empresa.»
- **En pantalla:** rótulo `PASO 1 DE 5 · ENTRAR`; título "Configuración → **Información del negocio.**"; rótulo
  anclado "Ver detalles → **estado de verificación**"; aro en el botón `Ver detalles`.
- **Foco:** abre a 1,0× (se ve la pantalla entera), a los 1,7 s la cámara va a 1,30× sobre
  `(372, 185)–(1752, 961)`: la columna de rótulos (razón social, dirección, teléfono, sitio) entra entera y el
  borde izquierdo cae en el margen de la página, sin cortar palabras; el resto se atenúa con blanco al 45 %
  (más claro que el resto del video, para que los rótulos y la fila del estado se lean sin esfuerzo); el botón
  `Ver detalles` (1592–1734 × 590–640) pulsa dos veces.
- **Privacidad:** se difuminan el nombre del portfolio en la barra, el logo del cliente arriba a la derecha, la
  razón social, el sitio y la línea "Creado por …" (ver tabla).

### 6 · `centro` — 8,0 s (PASO 1)

- **Captura:** `03-centro-seguridad-verificacion.png`.
- **Locución (v6):** «Te lleva al Centro de seguridad. En Verificación de la empresa elegís el caso de uso y
  tocás Iniciar verificación.»
- **En pantalla:** rótulo `PASO 1 DE 5`; título "Centro de seguridad, **Iniciar verificación.**"; rótulos
  "Verificación de la empresa" y "Caso de uso: cómo crear una cuenta de WhatsApp Business"; aro en
  `Iniciar verificación`.
- **Foco:** cámara a `(560, 620)–(1060, 930)` a 1,8×, con atenuado del resto; el aro pulsa sobre el botón
  (885–1015 × 845–885). Paneo corto desde el título del Centro de seguridad hasta la tarjeta.
- **Privacidad:** nombre del portfolio en la barra, logo del cliente y "Verificación para …" (el nombre de la
  empresa en la tarjeta).

### 7 · `empezar` — 7,5 s (PASO 1)

- **Captura:** `04-verifica-tu-empresa.png`.
- **Locución (v7):** «Meta te muestra tres pasos: los datos de la empresa, cómo confirmar la conexión y los
  documentos. Tocás Empezar.»
- **En pantalla:** rótulo `PASO 1 DE 5`; título "Tres pasos: **datos, conexión y documentos.**" Rótulos sobre
  los tres ítems del modal: `Datos`, `Conexión`, `Documentos`; aro en `Empezar`.
- **Foco:** modal completo a 1,35× `(610, 220)–(1175, 980)`; los tres rótulos aparecen en orden y el aro pulsa
  en `Empezar` (985–1135 × 928–965).
- **Privacidad:** el título del modal dice el nombre del portfolio ("Verifica …"): se difumina; barra y logo
  también.

### 8 · `pais` — 10,0 s (PASO 2)

- **Capturas:** `05-selecciona-pais.png` → `06-tipo-de-empresa.png` → `07-empresa-registrada.png`.
- **Locución (v8):** «Elegís el país, el tipo de empresa y si está registrada oficialmente. Si trabajás como
  monotributista o autónomo, va Sociedad unipersonal.»
- **En pantalla:** rótulo `PASO 2 DE 5 · TUS DATOS`; título "País, tipo de empresa **y registro.**" Tres
  píldoras que se van sumando: `Argentina` · `Sociedad unipersonal` · `Registrada`.
- **Foco:** tres tomas de ~3,3 s, cada una con la cámara en el modal a 1,4×; en 06, aro sobre la fila
  `Sociedad unipersonal` (630–1150 × 505–575) y un rótulo "monotributo o autónomo"; en 07, aro en `Registrada`
  (630–1150 × 435–505).
- **Privacidad:** solo barra y logo del cliente (en 06 y 07 además el "Verificación para …" del fondo atenuado).

### 9 · `razon` — 9,0 s (PASO 2)

- **Captura:** `08-nombre-empresa.png`.
- **Locución (v9):** «Cargás la razón social exactamente como figura en el papel. El nombre con el que te
  conoce la gente va como nombre alternativo.»
- **En pantalla:** título "La razón social, **letra por letra.**"; rótulos "Como en el documento" y "El nombre
  de fantasía va acá".
- **Foco:** cámara a 1,5× sobre los dos campos `(630, 480)–(1160, 660)`; el campo de razón social se resalta con
  aro (el valor ficticio ya está escrito en la captura preparada) y después el aro pasa al alternativo.
- **Privacidad:** los dos valores se **tapan y reescriben** (`ESTUDIO RIVADAVIA SRL`, `Estudio Rivadavia`);
  barra y logo, difuminados.

### 10 · `direccion` — 7,0 s (PASO 2)

- **Captura:** `09-direccion.png`.
- **Locución (v10):** «La dirección, igual que en el documento: calle y número, localidad, provincia y código
  postal.»
- **En pantalla:** título "La dirección, **como en el documento.**" Rótulo "Calle y número, no el nombre del
  barrio".
- **Foco:** cámara a 1,5× `(630, 500)–(1160, 830)`, con un barrido vertical suave que acompaña los cinco
  campos; cada campo se aroa al nombrarlo.
- **Privacidad:** los cinco valores se **tapan y reescriben** (`Av. Corrientes 1234`, `CABA`, `Ciudad Autónoma
  de Buenos Aires`, `Ciudad Autónoma de Buenos Aires`, `1043`); barra y logo, difuminados.

### 11 · `contacto` — 10,0 s (PASO 2)

- **Capturas:** `10-telefono-y-sitio.png` → `11-confirmar-identidad.png`.
- **Locución (v11):** «Un teléfono donde puedas recibir un código, y el sitio web de la empresa, que tiene que
  cargar de forma segura. Confirmás que no sos un robot y seguís.»
- **En pantalla:** título "Un teléfono que reciba códigos **y el sitio de la empresa.**"; rótulos "Tiene que
  poder recibir un SMS" y "El sitio, con https"; nota chica "https" en mono sobre el campo.
- **Foco:** 7 s en 10 a 1,45× `(630, 470)–(1160, 680)`, aro en el teléfono y después en el sitio; 3 s en 11 a
  1,4× `(610, 250)–(1175, 945)` con aro en el tilde de reCAPTCHA y en `Siguiente`.
- **Privacidad:** teléfono y sitio se **tapan y reescriben** (`11 5555-0000`,
  `https://estudiorivadavia.com.ar`); barra y logo, difuminados.

### 12 · `registro` — 8,0 s (PASO 3)

- **Captura:** `12-selecciona-tu-empresa.png`.
- **Locución (v12):** «Meta busca tu empresa en los registros públicos. Si aparece, elegís el que coincide con
  tu domicilio y tu CUIT.»
- **En pantalla:** rótulo `PASO 3 DE 5 · EL REGISTRO`; título "Meta busca en los **registros públicos.**";
  nota "El que coincide por domicilio y CUIT"; píldora "6 resultados".
- **Foco:** cámara a 1,35× `(628, 360)–(1170, 940)`; los tres registros quedan tapados con una máscara por fila y
  el foco es el título del modal, el contador y el radio elegido; una flecha señala el registro seleccionado (sin
  mostrar sus datos, que están tapados).
- **Privacidad:** los tres bloques de registros (nombre, domicilio, teléfono y CUIT, incluso parcialmente
  enmascarados por Meta) se tapan con una máscara por fila, recortada al texto; se dejan legibles los radios, el
  contador y "Mi empresa no figura en la lista".

### 13 · `detalles` — 7,0 s (PASO 3)

- **Captura:** `13-revisa-los-detalles.png`.
- **Locución (v13):** «Revisá los detalles. Acá Meta toma el teléfono del registro público y no te deja
  editarlo.»
- **En pantalla:** título "El teléfono lo pone **el registro.**"; rótulo "No se edita".
- **Foco:** cámara a 1,5× `(630, 420)–(1160, 740)`; aro en el campo de teléfono, que tiene el candado de solo
  lectura; los demás campos, fuera del encuadre o atenuados.
- **Privacidad:** nombre, dirección y CUIT difuminados; el teléfono se **tapa y reescribe** (`11 5555-0101`)
  para que el caso se siga; barra y logo, difuminados.

### 14 · `telefono` — 6,5 s (PASO 3)

- **Capturas:** `14-como-confirmar-conexion.png` → `15-confirma-tu-numero.png`.
- **Locución (v14):** «Ojo con esto: el código va a ese número, no al que cargaste vos.»
- **En pantalla:** título "El código va **a ese número.**"; rótulos "Llamada" · "SMS" · "WhatsApp" · con la
  misma posdata: "al número del registro".
- **Foco:** 3,5 s en 14 a 1,4× `(610, 240)–(1175, 800)`; los tres métodos tienen el mismo número (tapado), una
  llave los agrupa y un rótulo dice "el del registro". 3 s en 15 a 1,5× `(610, 320)–(1175, 660)` con aro en el
  campo bloqueado.
- **Privacidad:** el nombre en la frase y los tres teléfonos se difuminan; el valor del campo en 15 se tapa y
  reescribe (`11 5555-0101`); barra y logo, difuminados.

### 15 · `no-llega` — 7,0 s (PASO 3)

- **Captura:** `16-codigo-de-confirmacion.png`.
- **Locución (v15):** «Si está dado de baja, no llega nunca. Volvé atrás y elegí otro camino.»
- **En pantalla:** tarjeta de aviso (`warn`) "Si el teléfono está dado de baja, **el código no llega.**"
  Rótulo "No insistas: volvé atrás".
- **Foco:** cámara a 1,45× `(610, 330)–(1175, 660)`; el teléfono tapado queda con una X en `warn` encima y la
  tarjeta entra desde arriba a los 1,2 s. El campo de código se ve vacío.
- **Privacidad:** el teléfono de la frase se difumina y se le pone la X; barra y logo, difuminados.

### 16 · `atras` — 8,5 s (PASO 3)

- **Capturas:** `13-revisa-los-detalles.png` → `18-mi-empresa-no-figura.png`. **No se usa la 17**: en esa captura
  "Verificación de identidad" aparece elegida y con el foco, y el video recomienda el camino por correo (ver
  "Desvíos").
- **Locución (v16):** «Volvés atrás y elegís Mi empresa no figura en la lista. Así verificás con documentos, sin
  depender de ese teléfono.»
- **En pantalla:** título "“Mi empresa **no figura en la lista”.**"; rótulo "Volver atrás", sobre el botón
  `Atrás` de la 13; nota "Se verifica con documentos, sin el teléfono del registro".
- **Foco:** 3,6 s en 13 a 1,43× `(608, 306)–(1170, 852)` (el modal de los datos, con el teléfono del registro
  a la vista) y aro en `Atrás`; 4,9 s en 18 a 1,36–1,44×, con aro en la opción "Mi empresa no figura en la
  lista", que queda seleccionada, y en `Siguiente`. El resto, con el velo blanco del 62 % que usan todas las
  escenas de modal.
- **Privacidad:** registros de 18 tapados con una máscara por fila; nombre y teléfonos de 13, difuminados y
  reescritos; barra y logo, difuminados.

### 17 · `metodos` — 10,0 s (PASO 3)

- **Captura:** `19-metodos-sin-registro.png`.
- **Locución (v17):** «Meta te ofrece correo, llamada, mensaje de texto, WhatsApp o dominio. El correo es el
  recomendado, y es el que conviene si el teléfono del registro no sirve.»
- **En pantalla:** título "Correo electrónico: **el recomendado.**"; píldora `Recomendado` (la de la captura,
  resaltada); nota "Los otros métodos usan el número del registro".
- **Foco:** cámara a 1,4× `(600, 220)–(1180, 720)`; se aroa la opción de correo y se atenúan las tres que
  dependen del teléfono, con un rótulo "piden el teléfono" sobre ellas.
- **Privacidad:** el nombre de la empresa en la frase y el correo del dominio se difuminan; barra y logo,
  difuminados.

### 18 · `documentos` — 11,0 s (PASO 4)

- **Capturas:** `20-subir-documentos.png` → `21-documento-subido.png`.
- **Locución (v18):** «Subís un documento fiscal vigente, a nombre de la razón social, y marcás si trae la
  dirección o el teléfono. Acá se subió la póliza, que incluye la dirección.»
- **En pantalla:** rótulo `PASO 4 DE 5 · DOCUMENTOS Y CORREO`; título "Documento fiscal, **vigente y a nombre
  de la empresa.**"; píldora "Lo más fuerte: constancia de inscripción de ARCA"; nota "El documento no puede
  estar caducado".
- **Foco:** 5 s en 20 a 1,45× `(600, 120)–(1180, 660)` con aro en el selector de tipo de documento y en
  `Subir`; 6 s en 21 a 1,4× `(600, 100)–(1180, 560)` con aro en el archivo cargado y en la pregunta
  "¿Tu documento incluía el número de teléfono o la dirección?" (`Sí`).
- **Privacidad:** el nombre y el domicilio de los bullets de 20 se difuminan; el nombre del archivo se **tapa y
  reescribe** (`poliza-vigente.pdf`, sin la aseguradora); el resto del documento no se ve (solo el ícono PDF).
  Barra y logo, difuminados.

### 19 · `correo` — 8,5 s (PASO 4)

- **Capturas:** `22-confirma-correo.png` → `23-codigo-por-correo.png`.
- **Locución (v19):** «Confirmás un correo del dominio de la empresa y te llega un código de seis dígitos. Ese
  código no se comparte con nadie.»
- **En pantalla:** título "Un código de seis dígitos **al correo de la empresa.**"; nota "El código no se
  comparte ni se dicta"; contador chico "vence en 60 minutos".
- **Foco:** 4,5 s en 22 a 1,45× `(600, 120)–(1180, 520)` con aro en el campo de correo y en `Enviar correo
  electrónico`; 4 s en 23 a 1,5× `(600, 110)–(1180, 470)` con aro en "Volver a enviar el código" (el campo de
  código, vacío).
- **Privacidad:** las dos apariciones del correo del cliente se **tapan y reescriben**
  (`admin@estudiorivadavia.com.ar`); barra y logo, difuminados.

### 20 · `vencimientos` — 10,5 s (PASO 4)

- **Captura:** ninguna. Placa de cuidado, dos tarjetas.
- **Locución (v20):** «Dos cosas vencen y frenan el trámite: el código dura sesenta minutos, y un documento
  vencido se rechaza. Si pasa, se pide otro código o se sube un papel nuevo.»
- **En pantalla:** rótulo `CUIDADO`; título "Dos cosas **vencen.**" Tarjeta 1: `60` min · "El código de
  confirmación" · "Si se vence, pedí otro." Tarjeta 2: "Documento" · "Tiene que estar vigente: un papel
  caducado se rechaza."
- **Foco:** las dos tarjetas entran a la vez; un reloj de arena (`Icon`) en la primera y una hoja con tilde en
  la segunda; ninguna captura, para que el aviso se lea como consejo y no como parte de la UI.
- **Privacidad:** —

### 21 · `enviado` — 8,0 s (PASO 5)

- **Capturas:** `24-codigo-ingresado.png` → `25-informacion-enviada.png`.
- **Locución (v21):** «Lo cargás y listo: Información enviada. La pantalla dice dos días hábiles; el máximo que
  da Meta son catorce.»
- **En pantalla:** rótulo `PASO 5 DE 5 · LA REVISIÓN`; título "Información **enviada.**"; nota "Dos días
  hábiles en pantalla · hasta catorce según Meta".
- **Foco:** 3 s en 24 a 1,5× `(600, 100)–(1180, 560)`, con el código tapado y los seis puntos quietos;
  5 s en 25 a 1,3× `(600, 70)–(1190, 640)` con el tilde de reloj y el texto de los dos días.
- **Privacidad:** el correo de 24 y el campo del código se tapan (seis puntos; el código real no aparece ni se
  dicta); barra y logo, difuminados.

### 22 · `revision` — 11,0 s (PASO 5)

- **Captura:** `26-verificacion-en-revision.png`.
- **Locución (v22):** «El estado queda En revisión en el Centro de seguridad. Cuando Meta responda, te llega un
  correo: si aprueba, sube el límite; si rechaza, dice qué dato corregir.»
- **En pantalla:** título "Estado: **en revisión.**" (tarjeta angosta, 440 px, para no montarse sobre la
  captura); nota "Cuando responda: correo y Centro de seguridad · si rechaza, el motivo".
- **Foco:** la cámara va de la página entera a 1,88× sobre el bloque de verificación `(344, 228)–(1066, 634)`
  en 3 s: el título "Verificación de la empresa", el nombre de la empresa (difuminado) y la fila "En revisión"
  quedan grandes y limpios, con el velo blanco al 40 % (el más claro del video: es el remate). Aro en
  "En revisión". La tarjeta del título cae sobre el margen izquierdo de la captura, no sobre el encabezado.
- **Privacidad:** nombre del portfolio en la barra y "Verificación para …" (nombre de la empresa) se difuminan;
  logo del cliente también.

### 23 · `cierre` — 10,5 s

- **Captura:** ninguna. Placa blanca, logo oscuro.
- **Locución (v23):** «Queda en revisión. Si algo no coincide o no te cierra, escribinos por WhatsApp. La
  activación del número y de las llamadas va en otro video.»
- **En pantalla:** título "Queda **en revisión.**"; línea "Cuando responda: el correo y el Centro de seguridad";
  abajo en mono `app.atentina.com.ar` · `WhatsApp 351 700-2592`, con "Escribinos si un dato no coincide"; al pie,
  chico: "La activación del número y de las llamadas se ve aparte".
- **Foco:** el logo aparece primero, después el título y las líneas, y al final el CTA, que queda 2 s en pantalla
  junto con la nota del pie. Sin capturas: la verificación ya está contada.
- **Privacidad:** —

## Corte vertical (9:16)

Derivado del largo: por qué verificar, dónde se entra, qué datos se cargan, el caso del teléfono dado de baja y
cuánto tarda. Mismas capturas y mismo tratamiento de privacidad. Subtítulos quemados: se mira sin sonido.

| # | Escena | Capturas | Dur. |
|---|---|---|---|
| 1 | `intro` | — | 10,0 s |
| 2 | `porque` | — | 10,5 s |
| 3 | `donde` | 02 | 8,0 s |
| 4 | `centro` | 03 | 4,5 s |
| 5 | `datos` | 05, 08, 09, 10 | 9,5 s |
| 6 | `registro` | 12 | 6,5 s |
| 7 | `telefono` | 14, 16, 18 | 10,5 s |
| 8 | `documentos` | 20, 22 | 7,0 s |
| 9 | `envio` | 25, 26 | 6,0 s |
| 10 | `cierre` | — | 10,5 s |
| | **Total** | | **1:23,0** |

### V1 · `intro` — 10,0 s

- **Captura:** placa blanca con logo.
- **Locución (t1):** «Verificar tu empresa en Meta es gratis y se hace una vez. Es lo que habilita las llamadas
  de WhatsApp y el volumen para las plantillas. Te muestro cómo.»
- **En pantalla:** "Verificar tu empresa **en Meta.**"; subtítulo quemado "para las llamadas y las plantillas".
- **Foco:** título grande (Bricolage 100 px, 3 líneas), remate en `accent`; sin captura.
- **Privacidad:** —

### V2 · `porque` — 10,5 s

- **Captura:** placa con los dos números.
- **Locución (t2):** «Sin verificar, el número queda en doscientas cincuenta conversaciones por día y no recibe
  llamadas. Verificada, el nivel sube y las llamadas se habilitan.»
- **En pantalla:** rótulo `POR QUÉ`; `250` gris → `2.000` en acento; subtítulo "sin llamadas" → "con llamadas".
- **Foco:** los números ocupan el centro del cuadro; el 250 se tacha/torna gris al aparecer el 2.000.
- **Privacidad:** —

### V3 · `donde` — 8,0 s

- **Captura:** `02-ajustes-informacion-negocio.png`.
- **Locución (t3):** «Entrás a Configuración, Información del negocio, y tocás Ver detalles, en Estado de
  verificación de la empresa.»
- **En pantalla:** chip `PASO 1`; subtítulo "Configuración → Información del negocio"; rótulo "Sin verificar →
  Ver detalles".
- **Foco:** la captura entra recortada a la franja del estado (1,6×) ocupando el medio del cuadro; arriba el
  chip y el título, abajo el subtítulo. Aro en `Ver detalles`.
- **Privacidad:** las mismas regiones que la escena 5 del largo.

### V4 · `centro` — 4,5 s

- **Captura:** `03-centro-seguridad-verificacion.png`.
- **Locución (t4):** «En el Centro de seguridad, Iniciar verificación.»
- **En pantalla:** chip `PASO 1`; subtítulo "Centro de seguridad".
- **Foco:** zoom 1,9× a la tarjeta de verificación; aro en `Iniciar verificación`; el resto atenuado.
- **Privacidad:** nombre del portfolio, logo y "Verificación para …", difuminados.

### V5 · `datos` — 9,5 s

- **Capturas:** `05-selecciona-pais.png`, `08-nombre-empresa.png`, `09-direccion.png`,
  `10-telefono-y-sitio.png`.
- **Locución (t5):** «Cargás país, tipo de empresa, razón social igual que en el documento, dirección, teléfono
  y sitio.»
- **En pantalla:** chip `PASO 2`; subtítulo que cambia con la captura: "País" · "Razón social" · "Dirección" ·
  "Teléfono y sitio".
- **Foco:** cuatro tomas de ~2,4 s, cada una a 1,8× sobre el campo; el subtítulo cambia con un fundido de 6
  cuadros. Sin movimiento de cámara dentro de cada toma (el corte alcanza).
- **Privacidad:** valores tapados y reescritos, igual que en el largo; barra y logo, difuminados.

### V6 · `registro` — 6,5 s

- **Captura:** `12-selecciona-tu-empresa.png`.
- **Locución (t6):** «Meta busca tu empresa en los registros públicos y elegís el que coincide con tu
  domicilio.»
- **En pantalla:** chip `PASO 3`; subtítulo "Registros públicos"; nota "el que coincide por domicilio y CUIT".
- **Foco:** 1,7× sobre el título del modal y el radio elegido; registros tapados con la máscara por fila; una
  flecha marca el seleccionado.
- **Privacidad:** los tres bloques de registros, con la máscara por fila; barra y logo también.

### V7 · `telefono` — 10,5 s

- **Capturas:** `14-como-confirmar-conexion.png`, `16-codigo-de-confirmacion.png`,
  `18-mi-empresa-no-figura.png`.
- **Locución (t7):** «Ojo: el teléfono lo toma del registro y no se puede editar. Si está dado de baja, el
  código no llega. Volvé y elegí Mi empresa no figura en la lista.»
- **En pantalla:** chip `PASO 3`; subtítulo "El teléfono lo pone el registro"; aviso `warn` "Si está dado de
  baja, el código no llega"; al final, “Mi empresa no figura en la lista”.
- **Foco:** 3,5 s en 14 (los métodos con el número del registro), 3,5 s en 16 (el código al número viejo, con
  X), 3,5 s en 18 (la opción seleccionada). El subtítulo cambia con cada corte.
- **Privacidad:** el nombre y los teléfonos, difuminados; el código nunca aparece; registros de 18 con la máscara
  por fila.

### V8 · `documentos` — 7,0 s

- **Capturas:** `20-subir-documentos.png` → `22-confirma-correo.png`.
- **Locución (t8):** «Subís un documento fiscal vigente y confirmás por correo del dominio de la empresa.»
- **En pantalla:** chip `PASO 4`; subtítulo "Documento vigente + correo de la empresa".
- **Foco:** 3,5 s a 1,9× en el selector "Documento fiscal de la empresa"; 3,5 s a 1,9× en el campo de correo.
- **Privacidad:** bullets con nombre y domicilio, difuminados; correo tapado y reescrito; barra y logo.

### V9 · `envio` — 6,0 s

- **Capturas:** `25-informacion-enviada.png` → `26-verificacion-en-revision.png`.
- **Locución (t9):** «Queda En revisión: dos días hábiles según la pantalla, catorce como máximo.»
- **En pantalla:** chip `PASO 5`; subtítulo "En revisión · 2 a 14 días hábiles".
- **Foco:** 2 s en el modal "Información enviada"; 3 s en la tarjeta con "En revisión", que queda 1 s quieta
  al final antes del corte.
- **Privacidad:** nombre del portfolio y "Verificación para …", difuminados.

### V10 · `cierre` — 10,5 s

- **Captura:** placa blanca con logo.
- **Locución (t10):** «Cuando Meta responda, mirá el correo y el Centro de seguridad. Si algo no coincide,
  escribinos por WhatsApp. La activación del número y las llamadas va aparte.»
- **En pantalla:** píldora `EN REVISIÓN`; título "Cuando Meta responda, **te avisa.**"; línea "Correo +
  Centro de seguridad"; CTA `app.atentina.com.ar` · `WhatsApp 351 700-2592`; al pie, chico: "La activación
  del número y las llamadas, en otro video".
- **Foco:** dos tiempos: primero el título y la línea del correo; a los 5 s entran el CTA y la nota del pie, que
  quedan 3 s quietos. Sin capturas.
- **Privacidad:** —

## Privacidad

Todas las capturas tienen datos reales del cliente. Se preparan **antes** de Remotion, con
`capturas/preparar.py`, que escribe las copias limpias en
`public/proyectos/meta-verificacion-empresa/capturas/`. Nunca se versiona una captura sin limpiar.

**Tres acciones:**

- `difuminar`: pixelado 1/8 + gaussiano 12 (como en `meta-review-management`, pero más fuerte). El texto no se
  reconstruye.
- `tapar`: se pinta el interior del campo con su color de fondo y se reescribe el valor ficticio con
  Liberation Sans 15 px en `#1c1e21`. Se usa solo donde el valor es lo que se está enseñando; queda
  autocontenido, sin depender de coordenadas en Remotion. El color se muestrea en el borde del rectángulo: los
  campos de 08, 09, 10 y 22 son blancos y los bloqueados de 13 y 15, gris claro.
- `mascara`: como `difuminar`, pero recortado al bloque de texto de la fila (se detecta la tinta dentro de la
  ventana) y con un borde redondeado de 1 px. Se usa en los tres registros de 12 y 18, que incluyen a terceros:
  cada fila se lee como un registro tapado a propósito y no como una mancha suelta.

**Reglas:**

- Los rectángulos son aproximados (±12 px) y están en px del archivo original, que tiene tres alturas
  (1199, 820 y 764). El script verifica el tamaño del archivo antes de tocar y escribe `control/<captura>.png`
  con los rectángulos dibujados para revisarlos de un vistazo antes de generar.
- **El código de confirmación no se muestra ni se dicta.** En 24 el campo se tapa y se dibujan seis puntos
  (`••••••`). El código no aparece en el guion ni en ningún archivo del proyecto.
- **No se repiten los datos reales en este README**: la tabla dice *dónde* están, no cuáles son.
- El logo del cliente (arriba a la derecha) y el nombre en la barra superior aparecen en **todas** las capturas:
  van siempre difuminados, incluso cuando el fondo está atenuado.
- Los registros públicos de 12 y 18 incluyen a **terceros** (otras personas con el mismo apellido): se tapa cada
  fila con una `mascara`, que cubre el bloque entero (no solo los datos del titular) y llega hasta el borde de la
  tarjeta del pie, sin dejar la última línea asomando.

### Regiones por captura

Rect en px del original (1794 de ancho). En `tapar`, el rect es la ventana donde el script busca la línea de texto:
lo que se pinta y reescribe es el recuadro detectado (el del valor, no el del rótulo del campo), y esta tabla dice
el resultado. Las filas sin rect propio son la barra superior (176, 14, 384, 66) y el logo del cliente
(1708, 14, 1776, 66), que van en todas.

| Captura | Acción | Valor | Rect (x0, y0, x1, y1) |
|---|---|---|---|
| 01 | difuminar | — | 386, 21, 576, 50 (saludo con el nombre de la persona) |
| 01 | difuminar | — | 34, 91, 196, 133 (selector del portfolio) |
| 01 | difuminar | — | 402, 404, 666, 448 · 402, 853, 666, 882 (“portfolio empresarial de …”) |
| 02 | difuminar | — | 386, 167, 850, 242 (nombre, identificador y página principal) |
| 02 | difuminar | — | 387, 345, 440, 366 (razón social) |
| 02 | difuminar | — | 387, 513, 572, 537 (sitio) |
| 02 | difuminar | — | 387, 735, 730, 759 (“Creado por …”) |
| 03 | difuminar | — | 578, 778, 792, 808 (“Verificación para …”) |
| 04 | difuminar | — | 626, 495, 773, 521 (título “Verifica …”) |
| 06, 07 | difuminar | — | 620, 778, 800, 808 (“Verificación para …” del fondo) |
| 08 | tapar + reescribir | `ESTUDIO RIVADAVIA SRL` | 647, 521, 853, 541 |
| 08 | tapar + reescribir | `Estudio Rivadavia` | 647, 611, 697, 631 |
| 09 | tapar + reescribir | `Av. Corrientes 1234` | 647, 537, 812, 557 |
| 09 | tapar + reescribir | `CABA` | 646, 609, 759, 632 |
| 09 | tapar + reescribir | `Ciudad Autónoma de Buenos Aires` | 646, 681, 899, 701 |
| 09 | tapar + reescribir | `Ciudad Autónoma de Buenos Aires` | 646, 753, 870, 773 (cortado en el borde del campo, como Meta) |
| 09 | tapar + reescribir | `1043` | 911, 753, 952, 773 |
| 10 | tapar + reescribir | `11 5555-0000` | 753, 523, 846, 543 |
| 10 | tapar + reescribir | `https://estudiorivadavia.com.ar` | 646, 614, 834, 637 |
| 12 | máscara | — | 628, 492, 1115, 580 · 628, 586, 1115, 722 · 628, 726, 1115, 838 (los tres registros; el bloque detectado es el texto) |
| 13 | difuminar | — | 644, 452, 853, 475 (nombre) |
| 13 | difuminar | — | 644, 528, 1091, 553 (dirección) |
| 13 | tapar + reescribir | `11 5555-0101` | 646, 606, 765, 625 |
| 13 | difuminar | — | 644, 680, 780, 700 (identificación fiscal) |
| 14 | difuminar | — | 626, 390, 1090, 410 · 626, 412, 706, 432 (nombre, en dos líneas) |
| 14 | difuminar | — | 672, 474, 1100, 508 · 672, 548, 1055, 570 · 672, 610, 1100, 632 (las tres líneas con el teléfono) |
| 15 | tapar + reescribir | `11 5555-0101` | 753, 474, 853, 493 |
| 16 | difuminar | — | 911, 388, 1032, 411 (teléfono del registro, en la frase) |
| 17 | difuminar | — | 626, 200, 1090, 221 · 626, 221, 706, 241 (nombre, en dos líneas) |
| 17 | difuminar | — | 672, 284, 1100, 318 · 672, 357, 1060, 380 · 672, 422, 1100, 445 (las líneas con el teléfono) |
| 18 | máscara | — | 628, 310, 1115, 398 · 628, 402, 1115, 538 · 628, 544, 1115, 644 (los tres registros, hasta la tarjeta del pie) |
| 19 | difuminar | — | 626, 164, 958, 192 (nombre, en la frase) |
| 19 | difuminar | — | 672, 282, 945, 302 (correo del dominio) |
| 19 | difuminar | — | 672, 370, 1100, 408 · 672, 468, 912, 488 · 672, 545, 1110, 565 (las líneas con el teléfono) |
| 20 | difuminar | — | 634, 287, 1141, 343 (bullets con razón social y domicilio) |
| 21 | difuminar | — | 650, 115, 773, 136 (“BUENOS AIRES”, el domicilio cortado arriba) |
| 21 | tapar + reescribir | `poliza-vigente.pdf` | 699, 304, 946, 326 |
| 22 | tapar + reescribir | `@estudiorivadavia.com.ar` | 647, 308, 796, 329 |
| 22 | tapar + reescribir | `admin@estudiorivadavia.com.ar` | 646, 380, 822, 401 |
| 23 | difuminar | — | 930, 200, 1150, 225 (correo en la frase) |
| 24 | difuminar | — | 930, 172, 1150, 197 (correo en la frase) |
| 24 | tapar + reescribir | `••••••` | 646, 238, 704, 257 (el código nunca se ve) |
| 26 | difuminar | — | 578, 377, 975, 406 (“Verificación para …”) |

**Lo que se difumina entero es la línea, no el número.** Cuando el teléfono o el nombre de la empresa está dentro de
una frase (14, 17, 19), se difumina la línea completa: recortar el token exacto dejaba letras sueltas al costado y,
al costado, no había forma de garantizar el borde con los rects aproximados. Las capturas 12 y 18 van con una máscara
por fila (el texto tapado con borde redondeado) porque los registros incluyen a terceros y, además, así se lee que
están tapados a propósito.

## Voz, grafías y música

- **Voz:** `paula` en las dos versiones (23 líneas en el largo, 10 en el vertical). WER 2,6 %, 17,1 car/s;
  es la narradora del proyecto y el ritmo de tutorial le sienta bien. Sin `velocidad` (1,0): un tutorial no se
  acelera.
- **Nivel:** `ganancia_db` a medir con la mezcla; arranca en `-1.0` y se ajusta a −16 ± 1,5 LUFS.
- **Grafías a confirmar de oído:** `CUIT` (palabra, no deletreada), `portfolio`, `WhatsApp`. Se evitó `https`
  y `SMS` en la locución a propósito: la primera va escrita en pantalla y la segunda se dice "mensaje de
  texto". No hay tildes forzadas.
- **Números:** todos en palabras en la locución; en pantalla, `250` y `2.000` en mono con punto de miles.
- **Música:** pad propio, `musica_segundos` 220 en el largo y 85 en el vertical. Sin cortes ni hits: el video
  se usa para enseñar, no para vender.

## Propuesta visual (resumen)

- **Placas de marca en los extremos:** apertura y cierre en blanco, logo oscuro, frase en `ink` con el remate
  en `accent`. Nada de fondo oscuro.
- **Capturas a pantalla completa con cámara:** la captura llena el cuadro y una cámara con keyframes hace
  zoom y paneo al punto que importa (1,3× a 1,9×). Nunca se ve la captura entera más de 2 s.
  **Encuadre base:** las capturas de página completa (01, 02, 03, 26) entran enteras, ajustadas al alto sobre
  `bg2` y con sombra, porque interesa ver dónde está cada cosa; las de modal (04–25) cubren el cuadro, porque el
  fondo viene atenuado y el modal queda centrado. El zoom se aplica sobre ese encuadre.
- **Un solo foco por momento:** el resto se atenúa con blanco al 62 % (45 % en `donde` y 40 % en `revision`, donde
  el velo tapaba el dato) y la región activa lleva un aro de
  acento de 3 px. Los controles que se tocan pulsan dos veces (0,9 s); no hay cursor.
- **Títulos arriba a la izquierda** en tarjeta blanca: rótulo mono en `accent` (`PASO 3 DE 5 · EL REGISTRO`) +
  frase en Bricolage 800 con el remate en `accent`. Máximo 900 px de ancho para no tapar el foco.
- **Rótulos anclados:** tarjetas chicas con flecha de acento que señalan un campo o un botón, con una frase de
  hasta 6 palabras. Aparecen después del título (0,4 s) para no competir.
- **Subtítulos:** en el largo, una línea de bajada al pie solo cuando agrega algo que el título no dice; en el
  vertical, subtítulos quemados de una o dos líneas, siempre fuera del área del modal.
- **Tipografías y colores de `src/comun/theme.ts`**: Bricolage 800 para títulos, Figtree para el resto, IBM Plex
  Mono para rótulos, pasos, `250`/`2.000` y URLs; fondo blanco y grilla de puntos en las placas.
- **Fundidos de 8 cuadros** entre escenas; la apertura se funde 0,6 s sobre la primera.

## Afirmaciones y fuentes

- **La verificación es gratis, de una sola vez, y la inicia el cliente desde su portfolio; Atentina no tiene
  acceso a sus datos de Meta.** [`comercial/demos/simtecuida-verificacion-meta.md`](../../../../comercial/demos/simtecuida-verificacion-meta.md),
  encabezado e "Interno".
- **Sin verificar, el número queda en el primer nivel (250 conversaciones por día); verificado, el portfolio de
  Atentina está en 2.000.** [`docs/features/WHATSAPP.md`](../../../../docs/features/WHATSAPP.md), "Límites de
  Meta" (el número del cliente de este recorrido todavía dice `TIER_250` por la API; el portfolio de Atentina,
  2.000). **Matiz:** el nivel lo fija Meta según el volumen y la calidad; 2.000 es el tramo que documenta el
  checklist para este caso y el que piden las llamadas. El video dice "el nivel sube a dos mil" y no promete más
  que eso.
- **Las llamadas de WhatsApp por SIP piden un límite de envío de 2.000 o más por día.**
  [`docs/features/WHATSAPP.md`](../../../../docs/features/WHATSAPP.md), "Llamadas de WhatsApp por SIP" (línea
  ~349). La pantalla de verificación del portfolio también lo condiciona a "algunos productos de Meta".
- **Plantillas: Meta aprueba una por una; el límite alto es lo que da volumen para usarlas en campañas y
  avisos.** [`docs/features/WHATSAPP.md`](../../../../docs/features/WHATSAPP.md) y
  [`docs/features/META_APP_REVIEW.md`](../../../../docs/features/META_APP_REVIEW.md) (plantillas leídas y
  creadas en vivo; "Meta reviews each one").
- **Los pasos, los campos, los textos y los botones del recorrido** son los de las capturas del 25-nov-2026
  (`scratch/meta-verificacion-favio/`), tomadas en Meta Business Suite en español, ventana de 1794 px.
- **"La mayoría de los rechazos es por un dato que no coincide."** Checklist de verificación, punto 4
  ("La mayoría de los rechazos son por una diferencia acá") y "Si rechazan".
- **"Dos días hábiles" es lo que dice la pantalla final; el máximo publicado por Meta es de catorce días
  hábiles.** Captura 25 y checklist, "Después de enviar".
- **El código de correo vale 60 minutos y se puede reenviar.** Captura 22 ("válido durante 60 minutos") y
  captura 23 ("Volver a enviar el código").
- **El correo tiene que estar asociado a la empresa; Meta precarga el dominio del portfolio como sugerencia.**
  Capturas 19 y 22.
- **El documento tiene que estar vigente; el nombre legal tiene que figurar igual que en el formulario.** Checklist,
  "Documentos a tener a mano" y "Ojo con".
- **La constancia de inscripción de ARCA es el documento que mejor funciona.** Checklist, tabla de documentos,
  fila 1 (se dice en un rótulo, no en la locución: `ARCA` sin verificar cómo lo pronuncia la voz).

**Sin cifras de capacidad ni de latencia**, y sin logos de terceros agregados: la única UI que se ve es la de
Meta, tal cual la captura.

**Ilustrativo:** la empresa Estudio Rivadavia SRL, su CUIT, domicilio, teléfonos, sitio, correo y el nombre del
archivo. Los datos que se ven en pantalla son de un cliente real y están tapados.

## Capturas y preparación

Las 26 originales están en `scratch/meta-verificacion-favio/` (1794 px de ancho; alto 1199, 820 y 764 según la
ventana; UI en español). El detalle de cada una está en su `NOTAS.md`. Se preparan antes de Remotion con
`capturas/preparar.py`, que deja las copias limpias en `public/proyectos/meta-verificacion-empresa/capturas/` y la
original con los recuadros dibujados en `capturas/control/`.

```bash
# copia, difumina y reescribe; deja las limpias en public/ y un control en capturas/control/
cd marketing/videos/proyectos/meta-verificacion-empresa/capturas && \
  python3 preparar.py ../../../../../scratch/meta-verificacion-favio
```

El script verifica el tamaño de cada archivo antes de tocarlo. En `tapar` no pinta el rect de la tabla: detecta la
línea de texto adentro de esa ventana (agrupa las filas con tinta y se queda con la del valor), pinta con el color
de fondo muestreado arriba y abajo de la línea y escribe el dato de fantasía en Liberation Sans 18. Si el valor no
entra en el campo, lo corta como lo corta Meta. En `mascara` detecta el bloque de texto entero (todas las líneas con
tinta) y difumina ese recuadro con un borde redondeado. Los `control/<captura>.png` se miran con los recuadros rojos
(difuminar), verdes (máscara, con la ventana fina y el bloque detectado grueso) y azules (tapar, con la ventana fina
y el recuadro detectado grueso) antes de dar por buena una captura.

**Difuminado:** pixelado 1/8 + gaussiano 12, sobre la región ampliada 20 px para que no se derrame. Es más fuerte
que el de `meta-review-management` (1/14 + 10), que sobre el texto gris claro de los campos deshabilitados dejaba un
lavado casi blanco: con 1/14, en 12, 13 y 18 no se leía nada pero tampoco se veía que hubiera algo tapado.

Los PNG limpios se versionan en `public/proyectos/meta-verificacion-empresa/capturas/`; el corte vertical los reusa
con `staticFile("proyectos/meta-verificacion-empresa/capturas/…")`.

## Decisiones de implementación (v1)

- **La tarjeta del título mide 640 px**, no 900: con 900 tapaba el centro del modal, que en las capturas de 820 y
  764 de alto queda casi a lo ancho del cuadro; con 730 todavía tapaba el borde izquierdo y la flecha de volver. Con
  640 el título entra en dos o tres líneas a la izquierda y el modal se lee entero.
- **El atenuado es blanco al 62 %** (como pide el guion) y se ve sobre el texto, no sobre el fondo: los modales son
  blancos, así que el velo no cambia el fondo pero sí apaga lo que queda fuera del foco. Donde no hay foco, la
  página ya viene atenuada por Meta.
- **Un aro por control, con el rect del campo, no del texto**: los campos enfocados de Meta ya traen borde azul y el
  aro queda 13 px afuera para que no se confundan.
- **Las tomas de una misma escena se cruzan 5 cuadros** con fundido de entrada y salida; sin la salida, dos modales
  se veían superpuestos durante el cruce.
- **La locución arranca 0,5–0,9 s después del corte** para que la cámara llegue antes que la voz.
- **Sin cursor.** Los controles se marcan con el aro y el rótulo, como en el guion.
- **Las píldoras de `pais` y `empezar` van a la derecha**, en columna y se van sumando: son rótulos de lo que ya
  se eligió en cada toma, no anotaciones sobre el control (los ítems del modal son chicos y un rótulo encima los tapa).

Cuadros sueltos, para revisar sin renderizar: `./cuadros.sh 0.5 "<frames>"` los deja en `scratch/videos/mv-stills/`.

## Versiones

| Versión | Estado | Qué cambió |
|---|---|---|
| [v1](versiones/v1/NOTAS.md) | borrador | Guion de los dos formatos y render del horizontal (23 escenas, 16:9), con las capturas limpiadas y una máscara por fila en los registros públicos de 12 y 18. El vertical queda para después. |

## Próximo paso

1. **El corte vertical va como proyecto aparte** (`meta-verificacion-empresa-vertical`), para que `make video`
   renderice las dos con el mismo flujo y cada una tenga su tabla de versiones. Reusa las capturas limpias de este
   proyecto y el mismo `preparar.py`.
2. Mirar el render completo a ojo (los cortes de escena, sobre todo 14 y 15, que son cortos) y ajustar la locución
   de las líneas que el STT transcribió con números en dígitos (`v02` y `v20`).
