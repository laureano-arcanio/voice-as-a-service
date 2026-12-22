# Municipalidad de Río Segundo: la propuesta de encuestas ciudadanas, en video

- **Pedido (24-nov-2026, Laureano por la sesión principal, textual):** "armar un video con el contenido de este PDF.
  Una introducción que explique por qué and the two methods that we are presenting, de qué manera se implementaría,
  what is a campaign of meta, how desglosa the cost, what result, and what difference there is better llamadas in
  front of a conclusion. No more than a minute and two minutes as maximum. Concentrate en la información que es
  importante y que solucione el problema del cliente. No agregues detalles innecesarios."
- **Correcciones de la v2 (24-nov-2026):** el h1 es "Escuchar a los vecinos, con datos que sirven para decidir."
  (PDF v5); fuera toda mención a que las 50 llamadas son simultáneas; la voz masculina es `gonzalo`; en el costo,
  aclarar que la campaña de Meta se factura por impresiones y va por cuenta del municipio.
- **Pedido de la v3 (25-nov-2026, textual):** "Cambia el video: el precio tiene que ser lo último que se vea. no
  mostramos la pantalla de agendamos una reunion al final." El costo pasa a ser la última escena (después de la
  conclusión) y se elimina la pantalla de cierre con su locución; el video termina en el costo, con fundido a blanco.
- **Guion pedido:** intro (por qué importa escuchar con datos y los dos caminos), las dos vías, qué es una campaña de
  Meta (anuncio → clic → chat → agente → panel), cómo se implementa (pauta del municipio, medición de Atentina), el
  resultado esperado contra las telefónicas, la conclusión (WhatsApp seguro y el que más convierte; llamadas como
  control) y, al final, el costo desglosado. ~75-90 s de voz, 120 s como máximo absoluto.
- **Contexto:** reemplaza como pieza de venta al PDF
  [`riocuarto-propuesta`](../../../documentos/proyectos/riocuarto-propuesta/README.md) v5 (la carpeta del documento
  conserva el nombre viejo; el cliente es la **Municipalidad de Río Segundo**). Base:
  [`comercial/demos/riosegundo.md`](../../../../comercial/demos/riosegundo.md). Sigue el formato de
  [`baicenter-analisis`](../baicenter-analisis/README.md) y [`goldman-analisis`](../goldman-analisis/README.md).
- **Público:** Darío Chesta, intendente de Río Segundo, y su equipo. No técnico.
- **Mensaje:** escuchar a los vecinos con datos que sirven para decidir; WhatsApp con Click-to-WhatsApp es la vía
  segura y la que más convierte, con las llamadas como complemento de control; el precio, al final y sin sorpresas.
- **Formato:** 1920 × 1080, 30 fps, 100,6 s. Composición `riosegundo-analisis` (`src/Video.tsx`). Todo en
  blanco (VIDEOS.md); el agente es `AgenteLogo`. Piezas del diagrama copiadas de `laestrella-propuesta`, sin tocar
  `src/comun/`.

## Guion (v3)

`paula` a 1× y `gonzalo` en una línea (la segunda vía). Ortografía normal; números en palabras; pausas con puntuación.
`ganancia_db` −2,2 (a medir en la mezcla). Sin datos oficiales del municipio (población, intendente, seguidores) y
sin su logo ni su marca: se lo nombra como "Río Segundo" y "el municipio". Material de venta: no dice qué está
construido. El puente de entrada al costo es "Y el costo, en detalle:".

| Escena | Tiempo | Locución | Qué se ve |
|---|---|---|---|
| `intro` | 0–8,7 s | a1 (a los 2 s) "En Río Segundo, escuchar a los vecinos con datos que sirven para decidir. Proponemos dos caminos." | Blanco, la portada del PDF v5: logo, "PROPUESTA · MUNICIPALIDAD DE RÍO SEGUNDO · NOVIEMBRE 2026", "Escuchar a los vecinos, **con datos que sirven para decidir.**", "Encuestas ciudadanas por WhatsApp, con respuesta medible", índice de 4 secciones (las dos vías, la campaña, el resultado, el costo) y "Dos caminos para llegar a los vecinos, con cada respuesta medida" |
| `vias` | 8,1–19,8 s | a2 (paula) "El primero, el actual y más efectivo: anuncios de Meta con Click-to-WhatsApp, y la encuesta en el chat." · a3 (gonzalo) "El segundo, sin cargo: cincuenta llamadas salientes a adultos mayores." | "DOS FORMAS DE LLEGAR AL VECINO · Una encuesta, **dos caminos.**" Dos tarjetas: la azul (anuncios de Meta con Click-to-WhatsApp, Facebook/Instagram → WhatsApp) y la verde ("Sin cargo", 50 llamadas salientes, adultos mayores, "Estrato de control"); abajo, "La misma encuesta, en dos canales, **en el mismo panel.**" |
| `campana` | 19,8–33,25 s | a4 "Una campaña de Meta es un anuncio en Facebook e Instagram. El vecino hace clic, y el chat se abre solo." · a5 "El agente hace la encuesta, y cada respuesta queda atribuida a la campaña, al anuncio y al segmento." | "QUÉ ES UNA CAMPAÑA DE META · Un anuncio, un clic, **y la encuesta en el chat.**" El diagrama del PDF en cuatro cajas (El anuncio, WhatsApp, La encuesta con el logo y la onda, La medición) con el clic, el chat y los datos viajando; banda de atribución con chips campaña · anuncio · segmento · barrio · edad, panel y CSV |
| `implementa` | 33,25–44,85 s | a6 "El anuncio sale de la cuenta de Meta del municipio, y la pauta se calcula aparte. Atentina configura el agente, mide, y entrega panel y CSV. Las cincuenta llamadas son una prueba." | "CÓMO SE IMPLEMENTA · La campaña la lanzan ustedes. **La medimos nosotros.**" Dos columnas: la pauta del municipio (cuenta de anuncios, a su cuenta, sirve para las siguientes) y la medición de Atentina (agente, medición del clic, panel y CSV); abajo, la puesta en marcha en 4 pasos, con "50 llamadas de prueba" en la salida |
| `resultado` | 44,85–67,3 s | a9 "El noventa y tres coma cinco por ciento de los internautas mayores de dieciséis usa WhatsApp, y lo abre treinta y siete veces por día." · a10 "El sesenta por ciento inicia la encuesta, y el noventa y dos la completa. Las telefónicas de hoy quedan en cinco al siete por ciento." · a11 "Quinientas encuestas completas dan un margen de cuatro a cinco puntos, con noventa y cinco por ciento de confianza." | "QUÉ RESULTADO ESPERAR · El canal ya está **en el bolsillo de los vecinos.**" 93,5 % y 37 veces por día; 60 % inicia → 92 % completa; 5-7 % del teléfono discado; banda azul "500 encuestas completas → ±4-5 puntos, con 95 % de confianza" |
| `conclusion` | 67,3–77,9 s | a12 "Por eso, WhatsApp con Click-to-WhatsApp es la vía segura: el vecino inicia el chat, con opt-in real. Y es la que más convierte. Las llamadas quedan como complemento de control." | "LA CONCLUSIÓN · WhatsApp es la vía segura, **y la que más convierte.**" Dos columnas, como el PDF: protege la cuenta (Meta prohíbe campañas políticas en su API, el chat lo inicia el vecino, ventana de 24 h) y maximiza la conversión (93,5 % / 37 veces; 60 % / 92 %; 5-7 %); abajo, "Las llamadas quedan como complemento de control" y "Click-to-WhatsApp" |
| `costos` | 77,9–100,6 s | a7 "Y el costo, en detalle: cien mil pesos por cada quinientas conversaciones, de tres o cuatro turnos. Cero coma cero veintiséis dólares por mensaje de Meta. La campaña de Meta se factura por impresiones, y va por cuenta del municipio." · a8 "Ciento treinta mil pesos por cada quinientas llamadas, de doscientas a quinientas por día. Y las cincuenta llamadas de prueba, sin cargo." | **Última escena.** "CÓMO SE DESGLOSA EL COSTO · Cuatro cifras, **sin sorpresas.**" Las cuatro tarjetas del presupuesto del PDF v5: ARS 100.000 / 500 conversaciones, USD 0,026 por mensaje, ARS 130.000 / 500 llamadas (200-500 por día) y 50 llamadas sin cargo; al pie: "La campaña de Meta se factura por impresiones y va por cuenta del municipio."; las cuatro tarjetas quedan hasta el fundido a blanco |

## Afirmaciones y de dónde salen

Todo sale del PDF `riocuarto-propuesta` v5 (y sus fuentes, en el README del documento), salvo donde se indica:
- **Dos vías (Meta/Click-to-WhatsApp y 50 llamadas salientes sin cargo a adultos mayores):** PDF, hoja 1 (dos formas)
  y hoja 2 (prueba de concepto). La segunda vía es un estrato de control, no una campaña; no se dice que sea
  simultánea.
- **El anuncio sale de la cuenta de Meta del municipio, la pauta es a su cuenta y se calcula aparte:** PDF, hoja 2.
- **Presupuesto:** PDF, hoja 2, textual: ARS 100.000 por cada 500 conversaciones (3 o 4 turnos), USD 0,026 por
  mensaje de Meta, ARS 130.000 por cada 500 llamadas (200-500 por día) y 50 llamadas sin cargo con informe.
- **La campaña de Meta Ads se factura por impresiones y va por cuenta del municipio:** PDF v5, fila "WhatsApp ·
  campaña de Meta Ads" y nota del presupuesto ("Meta factura la campaña aparte, por impresiones"). El valor de
  Atentina no la incluye.
- **93,5 % de los internautas mayores de 16 en Argentina usa WhatsApp y lo abre 37 veces por día:** PDF, hoja 1
  (Del Sur Diario, oct-2026). Se dice "internautas", no "argentinos": es la población de la fuente.
- **60 % inicia la encuesta y 92 % de los que inician la completa:** PDF, hoja 1 (IPA/J-PAL, 2015). En el teléfono
  discado, 5-7 % (El Confidencial, nov-2025, en la hoja 1 y en `riosegundo.md`, 5.1).
- **500 encuestas completas → ±4-5 puntos con 95 % de confianza:** PDF, hoja 2 ("Tamaño del piloto").
- **Meta prohíbe las campañas políticas en su API; el vecino inicia el chat (opt-in real) y la conversación corre en
  la ventana de servicio de 24 h:** PDF, hoja 1 (política de WhatsApp Business de Meta, leída el 24-nov-2026).
- **Omitido a propósito:** población, intendente, seguidores y datos oficiales del municipio; su logo y su marca; el
  caso Oppers (500 en 6 días) y la referencia de pauta USD 0,6-2,4 por conversación, para no sumar detalle; no se
  dice qué está construido.
- **Contacto:** el video v3 no muestra contacto ni CTA final (pedido del usuario); el del PDF es
  `landing/src/data/site.ts`.

## Decisiones a revisar

- **Blanco, no oscuro.** El pedido original de escenas decía "intro oscura como la portada del PDF" y "cierre
  oscuro"; el PDF es blanco (solo la banda de contacto es oscura) y VIDEOS.md pide que todo video empiece y termine
  en blanco. Se hizo en blanco, con la estructura de la portada. Si se prefiere oscuro, es un cambio de minutos en
  `escenas.tsx`.
- **"Desglosado" se dijo "en detalle"** (a7): el TTS/STT oyó "deslosado"; el rótulo en pantalla sigue "Cómo se
  desglosa el costo".
- **La prueba de concepto no lleva cifra de conversión:** el PDF dice que sirve para corregir el sesgo del canal
  (el IVR deja 55 % / 77 %), pero el video no lo suma para no alargar; queda "estrato de control".
- **El costo al final y sin cierre (v3):** el video termina en la escena de costo, con las cuatro tarjetas y el
  fundido a blanco; no hay pantalla de "¿Agendamos una reunión?" ni contacto nuevo.

## Versiones

| Versión | Fecha | Duración | Qué cambió | Estado |
|---|---|---|---|---|
| [v1](versiones/v1/NOTAS.md) | 24-nov-2026 | 101,1 s | Primera versión: las dos vías, la campaña de Meta, la implementación, el costo del PDF, el resultado y la conclusión | cerrada |
| [v2](versiones/v2/NOTAS.md) | 24-nov-2026 | 104,8 s | H1 del PDF v5 ("Escuchar a los vecinos, con datos que sirven para decidir"); fuera "en paralelo" (las 50 llamadas son una prueba); `gonzalo` en la segunda vía; el costo aclara que la campaña de Meta se factura por impresiones y va por cuenta del municipio | cerrada |
| [v3](versiones/v3/NOTAS.md) | 25-nov-2026 | 100,6 s | El costo pasa a ser la última escena, después de la conclusión, con el puente "Y el costo, en detalle:"; se elimina la pantalla de cierre con su locución; fundido a blanco al final | borrador |
