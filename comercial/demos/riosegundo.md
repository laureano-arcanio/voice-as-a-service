# Municipalidad de Río Segundo: base de conocimiento para la propuesta PDF (24-nov-2026)

El municipio pidió asesoría sobre **encuestas políticas / medición de opinión pública** de cara al ciclo
electoral y les presentamos un análisis verbal; el PDF es la continuación de ese análisis. Persona objetivo:
**Darío Chesta, intendente** (sin cargo de área identificado para medición; la web municipal está en
refundación y no publica organigrama de comunicación). Sin fila en el CRM el 24-nov-2026: verificar `GET
/api/leads/check` antes de cargar (la API no respondió al armar esta base).

> Corrección de cliente (24-nov-2026): se había investigado por error a la Municipalidad de Río Cuarto
> ([riocuarto.md](riocuarto.md), queda como historial); esta es la base del cliente real.

- **Fuentes, leídas el 24-nov-2026:** el sitio municipal (home, institucional, guía de trámites, horarios,
  fichas de trámites con WhatsApp por área), directorios (Municipios & Comunas, Tavily), Wikipedia, la
  plataforma de reclamos y pagos municipalidad.com/rio2 y las fichas públicas de Facebook, Instagram y X.
  **El sitio no respondió desde este host** (curl y WebFetch con timeout): se leyó vía índice de búsqueda,
  extractos en `raw/`. Links en la parte 9.
- **Copia local:** `scratch/prospectos/riosegundo/raw/` (extractos del sitio, Wikipedia, prensa de Chesta,
  redes y directorios, plataforma de reclamos).
- **No se encontró:** email publicado del intendente o de un área de Comunicación/Estatística; si la línea
  municipal de WhatsApp (3572 588558) es app o API; si tienen chatbot; seguidores exactos de sus redes; si
  pautan hoy en Meta (Ad Library no se pudo abrir sin sesión); base de teléfonos de adultos mayores.
- **Partes 1 a 5:** datos. Las partes 6 a 8 son nuestras y hay que validarlas con el intendente.

## 0. Resumen para la propuesta

- **Quién es:** ciudad cabecera del departamento Río Segundo, en el corredor Córdoba–Rosario (ruta 9/autopista),
  a media hora de la capital provincial. **22.115 habitantes** (Censo 2022); junto a Pilar forma el aglomerado
  **Río Segundo–Pilar de 47.900**, duodécimo urbano de la provincia. Slogan oficial: "La Ciudad Que Queremos".
- **Intendente:** **Darío Chesta (Hacemos Unidos por Córdoba/PJ)**. Gobierna desde 2019 (se le ganó por ~100
  votos al radicalismo), reelecto en 2023 con el **52,83 %**. En marzo 2026 pidió licencia para ser Secretario
  de Viviendas provincial (interinato de Ricardo Granja) y **retomó la intendencia el 3-ago-2026**: mandato
  hasta 2027, cuando vencen a la vez el ciclo municipal y el provincial/nacional.
- **Los 3 dolores con evidencia:**
  - **D1, canales municipales fragmentados y en re-obra:** la web está "construyendo nuestro nuevo sitio web"
    y ya publican **al menos 3 números de WhatsApp distintos por área** (municipal 3572 588558, SerMAS 3572
    543863, AFIM 3572 588614), cada uno con su bandeja; los turnos son "presencial por orden de llegada".
  - **D2, ventanilla de mañana:** atención municipal de **7:30 a 13:00** (SerMAS y Tributarios hasta 13:30 con
    miércoles a la tarde): fuera de horario no hay canal de conversación.
  - **D3, medición de opinión hecha afuera y cara:** no hay en el municipio área de estadística ni mención
    pública de encuestas; la alternativa real es una consultora externa, y las telefónicas discadas no pasan
    del 5-7 % de respuesta (parte 5.1). Para un intendente de Llaryora con elecciones provinciales y
    municipales en 2027, la medición es un servicio que hoy compra afuera.
- **Competencia:** consultoras de encuestas tradicionales (CATI + paneles); sin marca local dominante visible.
- **El caso a mostrar:** **anuncio de Meta con Click-to-WhatsApp + encuesta ciudadana por agente de Atentina**
  (la actual y más efectiva de las dos vías) con atribución del clic por campaña/anuncio/segmento, más una
  **prueba de concepto gratuita de 50 llamadas salientes a adultos mayores** como estrato de control.
- **La oferta (cotización nov-2026, definida por el usuario):** WhatsApp ARS **100.000 por 500 conversaciones**
  (3-4 turnos cada una) + **USD 0,026 por mensaje** que cobra Meta; llamadas salientes ARS **130.000 por 500
  llamadas** (200-500 por día); **PoC gratis de 50 llamadas** a adultos mayores; la pauta de Meta es **a cuenta
  del municipio** y se calcula aparte.

## 1. La persona: Darío Chesta

- **Cargo:** intendente de Río Segundo. Gobierna desde 2019 (Hacemos por Córdoba, hoy Hacemos Unidos por
  Córdoba/PJ), reelecto 26-jun-2023 con el **52,83 %** frente al 19,02 % de Juntos por el Cambio y 12,95 % de
  LLA (Política Córdoba Verdad, 26-jun-2023).
- **El ida y vuelta 2026:** en marzo pidió licencia para ser **Secretario de Viviendas de la Provincia**
  (gabinete de Llaryora); asumió como interino Ricardo Granja, titular del Concejo; el 3-ago-2026 **anunció su
  regreso** "dejar su cargo en el Gobierno de la Provincia y retomar sus funciones como Intendente".
- **Su agenda declarada (su comunicado, ago-2026):** "Se vienen meses de mucho trabajo, **austeridad y presencia
  en cada barrio**, cuidando cada recurso del municipio"; en marzo: "el progreso no se construye desde un
  escritorio, sino **caminando los barrios, escuchando a los vecinos**". Gancho directo: la medición barrial por
  WhatsApp y teléfono es "escuchar a los vecinos" con datos y presupuesto acotado.
- **Cómo se comunica con él:** sin email publicado; la casilla general es mesadeentrada@riosegundo.gob.ar. Sus
  anuncios salen por las redes del municipio y prensa local (Ruta 9 Noticias). Sin LinkedIn personal verificado.

## 2. La empresa: Municipalidad de Río Segundo

### 2.1 Datos

- **Ciudad:** Río Segundo, departamento homónimo, Córdoba. **22.115 habitantes** (Censo 2022; 20.427 en 2010),
  aglomerado Río Segundo–Pilar **47.900**, duodécimo de la provincia. Sobre ruta 9/autopista Córdoba–Rosario,
  en el corredor metropolitano; parque industrial municipal con frigorífico exportador (Logros S.A.).
- **Intendente:** Darío Chesta (Hacemos Unidos por Córdoba/PJ), desde 2019, reelecto 2023 (52,83 %),
  **retomó el cargo el 3-ago-2026** tras la licencia de marzo. Interinato de Ricardo Granja (titular del
  Concejo; Marcela Bugedo lo preside). Mandato hasta 2027.
- **Estructura visible en el sitio:** institucional con secretarías por ficha (ej. **Secretaría de Control y
  Prevención Ciudadana**, José Sincovich: seguridad vial, defensa civil, Centro de Monitoreo, Dirección de
  Licencias). **La web está en refundación**: "Estamos construyendo nuestro nuevo sitio web… una nueva manera
  de comunicarnos".
- **Calendario a anotar:** vencen juntos el mandato local, el provincial y el nacional en **2027**; es el ciclo
  natural de la medición (en 2023 Llaryora sacó 53,53 % en la ciudad).

### 2.2 Locales, horarios y contacto

| Canal | Dato | Nota |
|---|---|---|
| Sede | San Martín 1090 (CP 5960) | Lun a vie de **7:30 a 13:00** |
| Teléfonos | (03572) 425505 / 425522; 428233; 421909/421207 | Mesa de entrada 03572-421009 (bio de Instagram) |
| **WhatsApp municipal** | **3572 588558** | En la bio de Instagram, junto a "Centro de Atención al Vecino 147 / 108". **No verificamos si es app o API** |
| WhatsApp por área | SerMAS 3572 543863; AFIM (transporte) 3572 588614 | Publicados en fichas de trámite de la guía |
| SerMAS (agua) | (03572) 424005, sermasriosegundo@hotmail.com | Rivadavia 1099 |
| Juzgado de Faltas | 3572-424477, juzgadodefaltas@riosegundo.gob.ar | Rivadavia 1056 |
| Emails | mesadeentrada@riosegundo.gob.ar; afim@…; juzgadodefaltas@… | Dominio @riosegundo.gob.ar |
| Portal | municipalidad.com/rio2 | Pago de deuda, eTicket, eTrámites, login "Mi Muni" |

- **Lo importante para Atentina:** son **3 números de WhatsApp publicados** (más el 147/108 de atención al
  vecino por teléfono), cada área con su bandeja; y los turnos de la guía son "de manera presencial por orden
  de llegada".

### 2.3 El sitio

- WordPress con dominio propio (riosegundo.gob.ar) en **re-fundación**: el home avisa "nuevo sitio web" y
  reenvía al portal; la **guía de trámites** ya funciona con fichas por trámite (costo, contacto con WhatsApp,
  turnos, requisitos, demoras) y se autodescribe "clara y accesible… buscamos mejorar la experiencia del
  ciudadano". Prensa Río 2 publica avisos (farmacias de turno, horarios actualizados jun-2026).
- **Plataforma externa municipalidad.com/rio2:** pagos, deuda, trámites con login, y el **formulario de
  reclamos** (alumbrado, ambiente, cementerio, prevención, recolección, obras, calles, Defensa Civil) con
  geolocalización por calle y número sobre OpenStreetMap.
- Sin chat, sin chatbot visible. Tecnología de bajo costo; la refundación es la señal de que la agenda digital
  está viva.

### 2.4 Redes, publicaciones y videos

| Red | Cuenta | Dato (24-nov-2026) |
|---|---|---|
| Facebook | /riosegundomunicipalidad | "Cuenta Oficial… La Ciudad Que Queremos" |
| Instagram | @riosegundomunicipalidad | Bio con mesa de entrada, 147/108 y **WhatsApp 3572 588558** |
| X | @riosegundomuni | Activa (convocatorias y empleoyfamilia) |
| LinkedIn | página del municipio | 42 seguidores (ficha Tavily) |

- No se pudo leer cantidad de seguidores ni frecuencia (las fichas sin sesión no las muestran). **No se pudo
  verificar si pautan en Meta** (Ad Library sin sesión): pregunta para la charla.

### 2.5 Lo propio del rubro

- **Atención al vecino por teléfono (147/108)** más WhatsApp por área: la bandeja de reclamos existe, pero la
  guía de trámites no muestra ningún canal de consulta o medición digital.
- Horarios extendidos solo los miércoles en 4 oficinas: la ventanilla es de mañana (parte 2.2).
- Sin área de estadística ni programa de participación con datos visible en el sitio (a diferencia de Río
  Cuarto): toda medición la compran afuera o la improvisan.

## 3. Servicios de referencia y precios

No aplica catálogo comercial: es un municipio (ServMAS, licencias, habilitaciones, tributarios). Referencias de
**nuestro** precio para esta cotización (definidas por el usuario, nov-2026):

- **WhatsApp (encuesta por CTWA):** ARS **100.000 por cada 500 conversaciones** (3-4 turnos cada una) +
  **USD 0,026 por mensaje** que cobra Meta.
- **Llamadas salientes:** ARS **130.000 por cada 500 llamadas**, con capacidad de **200-500 por día**.
- **Prueba de concepto: gratis** — 50 llamadas salientes a adultos mayores.
- **Pauta de Meta Ads: a cuenta del municipio**, se calcula aparte (referencia de mercado en 5.1).
- La landing lista **Red** para "organismos con mucho volumen" a medida; el precio de la cotización reemplaza
  al catálogo en este cliente.

## 4. Competencia y contexto

- **Consultoras tradicionales:** CATI a móviles + paneles online; en el interior cordobés sin marca dominante
  visible. El Estado nacional contrató en 2024 a **15 consultoras y call centers** para sondeos (La Nación,
  dic-2024): el método establecido es caro y lento.
- **Cifras de mercado (validadas en la sesión principal; con fuente en la parte 5.1):** la encuesta por
  WhatsApp rinde 60 % de inicio y 92 % de finalización entre los que empiezan (IPA/J-PAL, 2015) contra 55/77 %
  del IVR; el caso Oppers en Argentina logró 500 encuestas finalizadas en 6 días con 48 % de respuesta y ~40 %
  de ahorro; las telefónicas políticas discadas quedan en 5-7 %.
- **Contexto del rubro en 2026:** WhatsApp en Argentina lo usa el **93,5 %** de los internautas mayores de 16
  el último mes y se abre **37 veces por día** (Del Sur Diario, oct-2026): el canal ya es universal entre los
  vecinos.

## 5. Dolores detectados (con evidencia)

| # | Evidencia | Qué dice | Qué resuelve Atentina |
|---|---|---|---|
| D1 | Home del sitio y fichas de trámite, 24-nov-2026 | Web en refundación ("estamos construyendo una nueva manera de comunicarnos") y **3 WhatsApps distintos por área** con bandejas separadas | Un agente municipal por WhatsApp con trazabilidad única, y la encuesta como primer caso |
| D2 | Pie del sitio y horarios (jun-2026) | Ventanilla de **7:30 a 13:00**; turnos "presencial por orden de llegada" | El agente encuesta 24/7: el vecino contesta cuando quiere, desde el anuncio |
| D3 | No hay área de estadística ni menciones de encuestas en el sitio; mercado en 5.1 | La medición se compra afuera; teléfono discado con **5-7 %** de respuesta y consultoras licitadas | CTWA a una fracción del costo por completa, en días, con atribución por segmento |

### 5.1 Cifras del mercado para el PDF (con fuente)

- **Canal:** WhatsApp lo usa el **93,5 %** de los internautas mayores de 16 años en Argentina el último mes y
  se abre **37 veces por día**, récord mundial (Del Sur Diario, oct-2026).
- **Finalización por canal** (IPA/J-PAL, working paper 2015): WhatsApp **60 % inicia y 92 % completa**; IVR
  telefónico 55 %/77 %; SMS 33 %/82 %.
- **Caso argentino Oppers** (Politicar, Ámbito, Los Andes, 2025-2026): **500 encuestas finalizadas en 6 días**,
  48 % de tasa de respuesta, 40 % de penetración de la base contactada, **~40 % más barato** que lo tradicional.
- **Línea de base a vencer:** encuestas telefónicas políticas con respuesta **por debajo del 5-7 %** de los
  números discados (El Confidencial, nov-2025, CEO/GAD3 España).
- **Costo por conversación abierta con CTWA en Argentina: ARS 930-3.630 ≈ USD 0,6-2,4** (benchmark Meta Ads AR
  2026, acucgroup); CPM AR **USD 5,2-8,5** (kandima LatAM 2026); CTR de CTWA **1,5-4 %**. Los mensajes dentro de
  la ventana de servicio son **gratis** (facturación por conversación de Meta desde julio 2025).
- **Llamadas salientes:** USD 0,04-0,40 por minuto a móvil AR; conversión discado → encuesta completa **5-15 %**.
- **Muestra:** para intención de voto con ±4-5 % se necesitan **n ≥ 400-600 encuestas completas** (95 % de
  confianza); "llegar a 10.000 personas" con la pauta mide tasa de conversión, no estadística.
- **Política de WhatsApp Business (business.whatsapp.com/policy):** **prohíben a partidos políticos, políticos,
  candidatos y campañas** usar la API; **los gobiernos y municipios no lo están** (usos de servicios
  ciudadanos). Lo restringido es el contenido de campaña: los templates de campaña política se rechazan. Para
  el municipio la vía segura es el anuncio con Click-to-WhatsApp: el vecino hace clic e inicia el chat él mismo
  (opt-in real), el agente encuesta dentro de la ventana de 24 h (mensajes de servicio) y queda registrada la
  atribución del clic (campaña/anuncio/segmento).
- **Anuncios SIEP** (transparency.meta.com): si el creativo es electoral, Meta exige autorización de identidad,
  disclaimer "Pagado por…" y aparición en la Ad Library. La creativa de "encuesta ciudadana" **sin figuras ni
  partidos** evita o simplifica la autorización.

## 6. Pistas de interés en voz, WhatsApp e IA

- **Ya operan por WhatsApp** y lo muestran: la bio de Instagram abre con el número municipal y las fichas de
  trámite publican el WhatsApp del área. El canal existe; falta que **encueste**, no solo atienda.
- **Están refundando la presencia digital** ("nuevo sitio web", "una nueva manera de comunicarnos"): momento
  natural para sumar el agente, no para insistir sobre un sistema cerrado.
- **La agenda de Chesta es territorial:** "presencia en cada barrio", "escuchando a los vecinos" (su
  comunicado, ago-2026). La encuesta con tablero por barrio es esa promesa, medida.
- **El tamaño no estorba:** con n ≥ 400-600 completas se cubre la ciudad entera con ±4-5 %; una encuesta de
  Río Segundo es una encuesta de todo el padrón municipal, algo que en una capital es imposible a este costo.
- **Adultos mayores:** no hay dato local de peso etario de la ciudad (el censo por edad quedó para validar);
  el estrato telefónico se sostiene en el dato nacional del rubro y se define con el municipio.
- **Lo que no hay:** ninguna mención pública de encuestas digitales, bots de WhatsApp o campañas CTWA.
  Oportunidad de instalarse antes del ciclo 2027 sin competencia visible.

## 7. El mejor caso de uso: encuesta de opinión pública por Click-to-WhatsApp + PoC telefónica a adultos mayores

### 7.1 La propuesta (dos vías)

1. **(a) La actual y más efectiva — anuncio de Meta (Facebook/Instagram) con Click-to-WhatsApp**, creativa de
   "encuesta ciudadana" (sin figuras ni partidos; ver la regla SIEP en 7.6): el vecino hace clic e **inicia el
   chat él mismo** — opt-in real y atribución por campaña, anuncio y segmento.
2. **El agente de Atentina administra la encuesta en el chat**, dentro de la ventana de 24 h: mensajes de
   servicio, sin revisión de template. Texto o nota de voz con acento argentino, una pregunta por vez (temas de
   interés, evaluación de los servicios, intención de voto como pregunta opcional).
3. **(b) Prueba de concepto gratuita de 50 llamadas salientes** a **adultos mayores**, el segmento que responde
   por teléfono y no hace clic en anuncios: sirve de **estrato de control** para corregir el sesgo de edad de
   la muestra de WhatsApp. Es una demo separada y sin cargo.
4. **Panel para el intendente:** completas **por canal, barrio y edad**, tasa de inicio y de finalización,
   **atribución del clic** (campaña/anuncio/segmento), comparación WhatsApp vs. teléfono, y **CSV** exportable.

### 7.2 Por qué es el mejor caso

- **Es el método más barato medido:** WhatsApp 60/92 % contra IVR 55/77 % y teléfono discado 5-7 % (parte 5.1);
  Oppers certifica que funciona en Argentina para encuestas de opinión.
- **El canal ya lo tiene la ciudad:** 93,5 % de uso de WhatsApp y las propias páginas de Meta del municipio;
  la creativa parte de audiencia propia.
- **Es la vía regulatoria segura:** los **municipios no están prohibidos** en la Política de WhatsApp Business
  (la prohibición es para partidos y campañas); preguntar temas sociales desde la cuenta municipal es uso de
  servicio. El estrato telefónico no pasa por Meta.
- **Statisticalmente honesto:** n ≥ 400-600 completas → ±4-5 %; la pauta se compra para tasa de conversión y
  cobertura de estratos, no para inflar la muestra (parte 5.1).

### 7.3 Guion de la demo (5 minutos, con el "momento wow")

1. **Antes:** número de WhatsApp de demo de Atentina con agente encuestador neutral (base de la parte 8);
   creativa de prueba de "encuesta ciudadana" apuntada a Río Segundo y alrededores.
2. **En vivo:** Chesta (o quien lo reciba) hace clic en el anuncio, contesta 5 preguntas en 40 segundos y ve
   que el agente responde con nota de voz si se le escribe una.
3. **El wow:** el **panel actualizado al minuto** — cuántos vecinos completaron, por barrio y canal, y de qué
   anuncio vinieron; en paralelo, la **grabación de una de las 50 llamadas a un adulto mayor** con la misma
   encuesta.
4. **Cierre:** comparación de la línea de base ("una telefónica discada completa el 5 % de los discados; aquí
   WhatsApp completa el 92 % de los que arrancan") y el paso siguiente: n ≥ 400-600 en 2 semanas con
   presupuesto acotado.

### 7.4 Qué hay hoy y qué falta (interno)

| Pieza | Estado |
|---|---|
| Agente de WhatsApp con texto y notas de voz | En producción |
| Campañas de WhatsApp y de llamadas | En producción ([`docs/features/CAMPANAS.md`](../../docs/features/CAMPANAS.md)) |
| Llamadas salientes (Anura) | En producción; **falta confirmar tarifa y capacidad para 200-500 llamadas/día** (ver [`docs/TELEFONIA_ANURA.md`](../../docs/TELEFONIA_ANURA.md)) |
| Reportes por conversación, canal y campaña con CSV | En producción ([`docs/features/REPORTES.md`](../../docs/features/REPORTES.md)) |
| Atribución del clic de CTWA | Disponible desde la campaña de Meta (campo de la conversación); mostrarla en el reporte |
| Pauta de Meta CTWA | **No la compramos nosotros:** el municipio necesita Business Manager verificado y su cuenta de anuncios; la pauta la pone ellos (o una agencia) apuntando al número del agente |
| Consentimiento y aviso de anonimato | Formato del agente; la política de uso de datos la redacta el municipio (LEGAL) |
| Base de teléfonos de adultos mayores para las 50 llamadas | **Falta definirla:** la provee el municipio o se muestrea con un proveedor de datos; a validar |

### 7.5 Fases sugeridas

1. **PoC (ya):** 50 llamadas salientes gratuitas a adultos mayores + mini encuesta por WhatsApp desde el
   anuncio de prueba. Sin costo para el municipio.
2. **Piloto (30 días):** n ≥ 400-600 completas con CTWA + estrato telefónico pagado (ARS 130.000 por 500
   llamadas); tablero por barrio.
3. **Ciclo 2027:** medición de opinión continua (onda mensual), montada sobre la misma base opt-in del vecino.

### 7.6 La oferta (cotización nov-2026)

- **WhatsApp — integración y operación:** ARS **100.000 por cada 500 conversaciones** (3-4 turnos cada una) +
  **USD 0,026 por mensaje** que cobra Meta. El monto de pauta es **del municipio** y se calcula aparte:
  referencia de mercado ARS 930-3.630 por conversación abierta (parte 5.1), ~450-1.000 conversaciones abiertas
  para llegar al n objetivo según la tasa de conversión (CTR 1,5-4 %).
- **Llamadas salientes:** ARS **130.000 por cada 500 llamadas**, a razón de 200-500 por día.
- **Prueba de concepto: 50 llamadas salientes a adultos mayores, gratis**, con resumen en el panel.
- **Regla de clasificación (a validar):** creativa de "encuesta ciudadana" sin figuras ni partidos evita o
  simplifica la autorización SIEP; si menciona elecciones o la gestión, aplicar SIEP por las dudas.
- **A validar antes de cerrar la propuesta:** (1) si el creativo cae en **SIEP**; (2) si el municipio **ya
  tiene WhatsApp con API** (3572 588558; si no, Embedded Signup propio de Atentina); (3) **tarifa y capacidad
  de Anura** para 200-500 llamadas/día; (4) **base de teléfonos de adultos mayores**; (5) si **pautan hoy en
  Meta** (Ad Library).

## 8. Base para el prompt del agente encuestador

### 8.1 Rol y tono

- **Rol:** "Sos Lucía, encuestadora de la Municipalidad de Río Segundo. Hacés una encuesta de opinión pública
  anónima para conocer qué temas les importan a los vecinos y cómo evalúan los servicios de la ciudad."
- **Tono:** neutral y cordial, de vos por WhatsApp con vecinos; con personas mayores en el teléfono, más
  pausado y de usted. Frases cortas, una pregunta por vez. Nunca opinar ni defender a ningún dirigente ni
  partido.

### 8.2 Reglas

1. **Anonimato:** abrir avisando que es anónima y toma ~2 minutos; pedir consentimiento explícito antes de la
   primera pregunta. Si no acepta, despedirse sin insistir.
2. **Neutralidad:** no sugerir opciones positivas ni negativas, no comentar las respuestas ("anoto, gracias").
3. **Sin promesas ni agenda de obras:** la encuesta solo consulta; los reclamos se registran y se avisa que van
   al Centro de Atención al Vecino (147/108, WhatsApp 3572 588558).
4. **Intención de voto:** pregunta opcional al final, sin presión, con "no sabe / no contesta" como respuesta
   válida.
5. **Por WhatsApp:** si el vecino manda nota de voz, contestar con nota de voz; una pregunta por mensaje.
6. **Por teléfono:** confirmar que es buen momento; si dice que no, cortar cortésmente y no reintentar el
   mismo día.
7. **Derivar:** pedidos de trámites, turnos o emergencias van al 147/108 con el dato de contacto, y quedan
   fuera del dataset de la encuesta.

### 8.3 Triage y datos

| Salida | Cuándo | Datos |
|---|---|---|
| **Encuesta completa** | Contesta todo | Edad (rango), barrio, sexo declarado, temas de interés (orden), evaluación de servicios (1-5), intención de voto (opcional) |
| **Parcial** | Corta a mitad | Las respondidas + motivo del corte |
| **Rechazo** | No quiere | Nada (registrar solo canal y franja horaria) |
| **Fuera de tema** | Pregunta por trámite o reclamo | Motivo y contacto → 147/108 |
| **Adulto mayor (teléfono)** | Estrato de control | Lo mismo; si no puede contestar ahora, agenda reintento en franja |

### 8.4 Preguntas para la charla (descubrimiento)

1. ¿Cuánto les cuesta hoy un sondeo o relevamiento externo, y cada cuánto lo hacen?
2. ¿El WhatsApp municipal (3572 588558) es app o API? ¿Quién lo administra y con qué bandeja?
3. ¿Pautan en Meta hoy? ¿Con qué Business Manager y quién maneja las campañas?
4. ¿Tienen base de teléfonos de adultos mayores (SerMAS, programas sociales) para el estrato de control?
5. ¿Qué preguntas exactas quiere ver Chesta en el tablero, y con qué desagregación (barrio, edad, sexo)?
6. ¿Qué calle o barrio es la prioridad de "presencia en cada barrio" para el primer corte?
7. ¿Quién firma la autorización si el creativo cae en SIEP?

## 9. Fuentes

- Sitio municipal (leído vía índice de búsqueda el 24-nov-2026; el sitio no respondió desde este host):
  https://riosegundo.gob.ar/ (home), /institucional/, /guia-de-tramites/,
  /horarios-de-atencion-al-publico/, fichas de trámite SerMAS y AFIM, /institucional/juzgado-de-faltas/.
- Portal y reclamos (24-nov-2026): https://www.municipalidad.com/rio2/reclamos y https://municipalidad.com/rio2/deuda;
  SerMAS: https://www.municipalidad.com/SERM/Home/Menu.
- Redes (24-nov-2026): https://www.facebook.com/riosegundomunicipalidad,
  https://www.instagram.com/riosegundomunicipalidad (bio con WhatsApp 3572 588558),
  https://x.com/riosegundomuni, LinkedIn de la página (42 seguidores, vía Tavily:
  https://tavily.com/knowledge/company/DFIM77uIUCmH).
- Directorio: https://municipiosycomunas.com.ar/rio-segundo (intendente, partido, teléfonos).
- Población: Wikipedia, "Río Segundo (ciudad)" (versión 10-may-2026): censo 2022 = 22.115; aglomerado
  Río Segundo–Pilar 47.900. https://es.wikipedia.org/wiki/R%C3%ADo_Segundo_(ciudad).
- Intendente: Ruta 9 Noticias, regreso a la intendencia (3-ago-2026):
  https://ruta9noticias.com/2026/08/dario-chesta-retoma-la-intendencia-de-rio-segundo-mi-mayor-compromiso-esta-aca-al-lado-de-los-vecinos/;
  licencia e interinato (4-mar-2026): https://cordobainteriorinforma.com/2026/03/04/rio-segundo-chesta-pidio-licencia-y-asumio-en-su-lugar-ricardo-granja/;
  reelección 2023 (26-jun-2023): https://politicacordobaverdad.com.ar/en-rio-segundo-dario-chesta-consiguio-la-reeleccion-otra-importante-victoria-para-llaryora/;
  elección 2019 (13-may-2019): https://www.lavoz.com.ar/politica/pj-le-arrebata-rio-segundo-ucr/.
- Cifras de mercado, política de WhatsApp y SIEP: ver parte 5.1 con sus fuentes.
- Precios de Atentina (landing): `landing/src/data/site.ts` (24-nov-2026); cotización de esta propuesta
  definida por el usuario (nov-2026), en la parte 3 y 7.6.
