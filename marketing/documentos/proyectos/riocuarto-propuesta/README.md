# Propuesta para la Municipalidad de Río Segundo (Córdoba)

- **Nombre del proyecto:** la carpeta se llama `riocuarto-propuesta` **por un error de nombre inicial** (la v1 se
  armó creyendo que el cliente era Río Cuarto). El cliente real es la **Municipalidad de Río Segundo (Córdoba)**:
  corregido en la [v4](versiones/v4/NOTAS.md). No se renombra la carpeta ni se mueven versiones para conservar el
  historial de git y de entregas; las v1-v3 quedan intactas como historial (mencionan "Río Cuarto").

## Historia del pedido y de las correcciones

- **Pedido (24-nov-2026, Laureano, textual):** "Hagamos un PDF con una propuesta que le podemos enviar al cliente
  que explique de manera sencilla cómo funciona la estrategia de clic to WhatsApp y cómo se integra con una campaña
  de marketing que ellos puedan lanzar para que luego también podamos medir desde dónde se hizo clic. Explicando por
  qué esa es la forma correcta para no arruinar la cuenta de WhatsApp y maximizar las conversiones. En la propuesta
  también incluye una demo gratis de 100 llamadas salientes con un target específico a agente mayor que es la que
  suele responder por llamada telefónica. Incluí detalles de que el costo de la campaña de marketing es a cuenta de
  ellos, y que esta es la forma más segura de asegurarse una alta tasa de conversión. Usa números de las estadísticas
  que me comentaste anteriormente y asegúrate de que no ocupe más de dos páginas."
- **Destinatario (corregido en la v4):** la **Municipalidad de Río Segundo (Córdoba)**, sin persona específica
  (desde la v2 el documento no nombra destinatario). La v1 decía "Roger Fabre, subsecretario de Comunicación de Río
  Cuarto" y "Equipo de Innovación": quedó corregida — era un error de cliente, y desde la v2 el PDF tampoco usa
  datos oficiales del municipio ni cargos. No hay que validar nada de eso para la v4.
- **Contexto:** el municipio pidió asesoría sobre encuestas políticas / medición de opinión pública y les
  presentamos un análisis verbal; esto se manda después de ese análisis. Base de conocimiento:
  [`comercial/demos/riosegundo.md`](../../../../comercial/demos/riosegundo.md) (la está armando en paralelo otro
  agente; referenciarla por ese path). La base de la v1 era la de Río Cuarto
  (`comercial/demos/riocuarto.md`): quedó como historial, desalineada del cliente real.
- **Objetivo (v3):** que aprueben la prueba de concepto de 50 llamadas salientes sin cargo y queden en marcha con
  la integración por WhatsApp con el presupuesto presentado.
- **Formato:** A4, **máximo 2 hojas** (restricción dura del pedido; la estructura estándar de 4-6 hojas queda
  reemplazada). `make doc P=riocuarto-propuesta V=<n> HOJAS=2`.
- **Indicaciones del pedido:** material de venta: todo se presenta como la oferta, sin decir qué está construido y
  qué no (ver "A validar"). **Sin precios de Atentina:** el único costo que aparece es la pauta de Meta, que es del
  municipio (referencia de mercado, no precio nuestro). Sin logo ni marca del municipio: el nombre ("Municipalidad
  de Río Segundo") escrito.

## Indicaciones de la v2 (24-nov-2026, Laureano, textuales)

"Este PDF no es para Roger, no ponemos destinatario final, solamente ponemos después del análisis que compartimos,
etc. No ponemos datos oficiales que hayas encontrado en Internet sobre la municipalidad. Mencionamos arriba que
también vamos a hacer o podemos ofrecerles un piloto de 100 llamadas gratis para ver qué resultado arroja la llamada
saliente telefónica directa. Básicamente le vamos a ofrecer las dos cosas. Modifico el PDF para que se entienda,
porque actualmente está solamente al final y no se entiende que es algo separado. Sino comentar inicialmente que
existen las dos formas y que la actual y más efectiva es a través de los anuncios de meta y WhatsApp, pero que se
puede hacer una prueba de concepto con 100 llamadas gratuitas."

## Indicaciones de la v3 (24-nov-2026, Laureano, textuales)

"Cambiemos la propuesta a cincuenta llamadas salientes. Tenemos que incluir el presupuesto de cuánto saldría de
hacer esta integración. Para las llamadas telefónicas, vamos a decir que el costo es de 130.000 pesos por cada 500
llamadas. Y que se pueden hacer entre doscientas y 500 por día. Para la integración con meta y whatsapp vamos a
decir que hay que calcular por otro medio cuánto cuesta la campaña de meta y el costo nuestro sería 100 mil pesos
por cada 500 conversaciones (3 o 4 turnos cada uno) + 0,026 que cobra meta por mensaje."

## Indicaciones de la v5 (24-nov-2026, Laureano, textuales)

- h1: "Conocer a sus vecinos, antes de que todos lo pregunten" no tiene sentido. Reemplazar por **"Escuchar a los
  vecinos, con datos que sirven para decidir."** (la promesa: datos de encuesta que sirven para gestión y
  decisiones municipales).
- Las 50 llamadas **no corren "en paralelo"**: es solo una prueba. Quitar toda mención de paralelismo.
- En el Presupuesto, aclarar que el Click-to-WhatsApp tiene además el costo de la **campaña de Meta**, que Meta
  factura **por impresiones** y corre a cuenta del municipio, sin confundirlo con el valor de Atentina por
  conversación.

## Estructura (v5)

1. **Hoja 1:** h1 **"Escuchar a los vecinos, con datos que sirven para decidir."**; entrada neutra ("Después del
   análisis que compartimos..."); bloque "Dos formas de llegar al vecino" en paralelo: (a) anuncios de Meta con
   Click-to-WhatsApp, la actual y más efectiva, que es la que el documento desarrolla, y (b) prueba de concepto de
   **50 llamadas salientes** sin cargo; "Cómo funciona" con diagrama SVG y 4 pasos; "Por qué es la forma correcta" en
   dos bloques con las cifras y el cierre "la forma más segura de asegurarse una alta tasa de conversión".
2. **Hoja 2:** "La campaña la lanzan ustedes. La medimos nosotros." (pauta a cuenta del municipio, medición de
   Atentina con panel + CSV); nota del tamaño de piloto (~500 encuestas completas para ±4-5 puntos); **sección
   propia "La prueba de concepto: 50 llamadas salientes, gratis"** (target adultos mayores, qué se mide, para qué
   sirve); **tabla de Presupuesto** antes de la puesta en marcha: campaña de Meta Ads a cargo del municipio (Meta
   factura por impresiones; referencia USD 0,6-2,4 por conversación), Atentina ARS 100.000 por cada 500
   conversaciones (3 o 4 turnos cada una), Meta USD 0,026 por mensaje, llamadas salientes ARS 130.000 por cada 500
   (entre 200 y 500 por día) y prueba de concepto 50 llamadas sin cargo; nota al pie de la tabla: "El valor de
   Atentina (ARS 100.000 / 500 conversaciones) no incluye la pauta: Meta factura la campaña aparte, por
   impresiones."; puesta en marcha en 4 pasos; pie de contacto.

Con la v2 el documento **no usa datos oficiales del municipio** encontrados en internet (población, equipo de
Innovación, chatbot de Economía, seguidores de redes, cargos): habla del problema y de la solución, por pedido del
usuario. Tampoco nombra destinatario ni cargos.

## Afirmaciones y de dónde salen (cifras de mercado, leídas el 24-nov-2026)

Desde la v2 el documento no usa datos del municipio; quedan las cifras de mercado y del método. Las referencias a
"parte N" apuntan a la base de la v1 (`comercial/demos/riocuarto.md`, historial): desde la v4 el cliente es Río
Segundo y la base vigente es `comercial/demos/riosegundo.md`; al mandarlo, cruzar las cifras y los "a validar"
contra esa base. Las fuentes de prensa propias de cada cifra (Del Sur Diario, IPA/J-PAL, El Confidencial,
benchmark de Meta) no dependen del municipio y quedan:

- **Meta prohíbe a partidos, candidatos y campañas usar la API de WhatsApp; templates de campaña se rechazan o
  suspenden la cuenta:** Política de uso de WhatsApp Business de Meta (base, parte 7.2 "Regulatorio"; los
  gobiernos/municipios no están prohibidos).
- **93,5 % de los internautas mayores de 16 usa WhatsApp y lo abre 37 veces por día:** Del Sur Diario, oct-2026
  (parte 5.1).
- **60 % de los contactados inicia la encuesta y 92 % de los que inician la completan; IVR telefónico 55 %/77 %:**
  IPA/J-PAL, working paper 2015 (parte 5.1).
- **Caso argentino: 500 encuestas completas en 6 días, 48 % de respuesta, ~40 % más barato que lo tradicional:**
  Politicar, Ámbito y Los Andes, 2025-2026 (caso Oppers; no se nombra en el documento).
- **Telefónicas políticas discadas por debajo del 5-7 % de los números discados:** El Confidencial, nov-2025
  (CEO/GAD3 España; parte 5.1).
- **USD 0,6-2,4 (ARS 930-3.630) por conversación abierta con CTWA en Argentina:** benchmark Meta Ads AR 2026
  (acucgroup; parte 5.1). La base (parte 5.1) anotaba que los mensajes de la ventana de servicio eran gratis según
  la facturación de Meta desde julio 2025; desde la v3 el documento sigue el precio dado por Laureano (USD 0,026
  por mensaje). Verificar con la facturación real de Meta antes de mandar.
- **~500 encuestas completas → margen de ±4-5 puntos con 95 % de confianza:** parte 5.1 (estándar de muestreo,
  n ≥ 400-600); "llegar a 10.000 personas" mide tasa de conversión, no estadística.
- **La pauta la pone el municipio:** su cuenta de anuncios de Meta (parte 7.4; Atentina no compra pauta). El
  documento dice "desde la cuenta de anuncios de Meta del municipio", sin mencionar sus páginas ni seguidores.
- **Referencia de mercado USD 0,6-2,4 (ARS 930-3.630) por conversación abierta:** benchmark Meta Ads AR 2026
  (acucgroup; parte 5.1).
- **ARS 100.000 por cada 500 conversaciones (3 o 4 turnos cada una); ARS 130.000 por cada 500 llamadas; capacidad
  de 200 a 500 llamadas por día; USD 0,026 por mensaje de Meta:** indicados por Laureano el 24-nov-2026 (pedido
  textual de la v3); a validar contra los costos reales de Anura y la facturación de Meta antes de mandar.
- **Presupuesto presentado como oferta:** material de venta, con fecha ("cotización de Atentina a noviembre de
  2026" en la línea de fuentes del PDF). No hay precio de pauta porque la calcula el municipio por otro medio.
- **50 llamadas sin cargo con informe incluido:** promesa comercial de Laureano (en la v1/v2 eran 100; desde la
  v3 son 50, pedido textual del 24-nov-2026).
- **Panel + CSV:** capacidad de reportes de la plataforma (docs/features/REPORTES.md, en producción).
- **Anonimato y ~2 minutos de la encuesta:** diseño del agente encuestador (base, parte 8.2).

## A validar antes de mandarlo

- **Prueba de concepto de 50 llamadas salientes:** promesa comercial de Laureano. Falta confirmar tarifa y
  capacidad de Anura para las llamadas en bloque (docs/TELEFONIA_ANURA.md) y la base de teléfonos de adultos
  mayores (la provee el municipio o se muestrea con un proveedor; parte 7.4).
- **Precios del presupuesto** (ARS 100.000/500 conversaciones, ARS 130.000/500 llamadas, 200-500 llamadas por día,
  USD 0,026 por mensaje): indicados por Laureano el 24-nov-2026; validar contra los costos reales de Anura y la
  facturación de Meta antes de mandar (la base anotaba la ventana de servicio como gratis; el documento sigue el
  precio dado por Laureano).
- **Sin precios de Atentina:** el piloto posterior se cotiza a medida (plan Red, "organismos con mucho volumen");
  el documento no menciona precio nuestro. Si lo piden, va en la reunión.
- **Si el creativo cae en SIEP:** anuncios de "encuesta ciudadana" sin figuras políticas ni partidos evitan o
  simplifican la autorización de anuncios de campaña de Meta; el paso 1 de la puesta en marcha lo contempla. A
  validar el creativo final.
- **Que el municipio pueda pautar desde su cuenta de Meta Ads** (Business Manager verificado): supuesto de la
  oferta, no verificado; hoy se sabe que la pauta la pone el municipio (parte 7.4).
- **Sin datos oficiales del municipio en el PDF:** por pedido del usuario (v2); si más adelante quieren sumarlos,
  son versión nueva.
- **Calendario electoral:** el documento no menciona elecciones ni 2027 (tono de "encuesta ciudadana"); el ciclo
  que van a perseguir queda anotado en la base como a validar (parte 7.6).
- **"Costo de la pauta a cuenta de ellos":** textual del pedido; a confirmar con el cliente antes de mandar.
- **Si la facturación de Meta aplica USD 0,026 por mensaje** a conversaciones de servicio iniciadas por el usuario:
  el precio va como lo dio Laureano; a validar contra la cuenta real de Meta.
- **"Meta factura por impresiones":** así lo dio Laureano en la v5 para la campaña de Meta Ads; el modo de
  facturación real de la campaña (impresiones, clicks o conversaciones) lo define el anunciante en Meta Ads. La
  nota al pie de la tabla aclara que el valor de Atentina no incluye la pauta.

## Versiones

| Versión | Fecha | Qué cambió | Estado |
|---|---|---|---|
| [v1](versiones/v1/NOTAS.md) | 24-nov-2026 | Primera versión, con datos del municipio y destinatario | borrador |
| [v2](versiones/v2/NOTAS.md) | 24-nov-2026 | Sin destinatario ni datos oficiales del municipio; las dos vías presentadas arriba; la prueba de 100 llamadas como sección propia | borrador |
| [v3](versiones/v3/NOTAS.md) | 24-nov-2026 | Prueba de 50 llamadas; tabla de presupuesto (ARS 100.000/500 conversaciones, ARS 130.000/500 llamadas, USD 0,026 por mensaje) | borrador |
| [v4](versiones/v4/NOTAS.md) | 24-nov-2026 | Cliente corregido: Río Cuarto → **Río Segundo** (encabezados, pie, title y "vecinos de Río Segundo"); nada más cambia | borrador |
| [v5](versiones/v5/NOTAS.md) | 24-nov-2026 | h1 "Escuchar a los vecinos, con datos que sirven para decidir"; sin "en paralelo" en las 50 llamadas; presupuesto: Meta factura la campaña por impresiones y nota al pie de que Atentina no incluye la pauta | borrador |
