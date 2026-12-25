# Guía de la UI

Cómo hacer cada cosa desde la UI (`http://<host>:8011/`; en este server `http://192.168.1.99:8011/`;
desde internet, `https://app.atentina.com.ar/`). Todo lo que hace la UI también se
puede hacer por la API (`/api/v1/docs`, solo con sesión de admin). La arquitectura está en
[`ARQUITECTURA.md`](ARQUITECTURA.md).

Hay dos roles, y cada uno trabaja en su área ([`ARQUITECTURA.md`](ARQUITECTURA.md#soporte-del-admin)):
- **Cliente:** usuario de un cliente, que solo ve lo suyo. Dentro del cliente hay dos roles
  ([`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md#roles-y-acceso-al-panel)): **Admin** maneja el panel, los
  accesos y los cobros; **Usuario** atiende y usa las funciones, y no ve en el menú Plan, API keys, Modelos,
  Secretos, WhatsApp ni Números (esas URL lo llevan a Inicio). Su panel (`/`) tiene este menú (los grupos se
  despliegan con un click; arranca abierto el de la pantalla actual):
  - Reportes, Conversaciones, Mensajes y Chat web, sueltos. Al entrar a `/` se abre Reportes.
  - **Agentes:** Mis agentes, Herramientas, Conocimiento, Secretos, Modelos y Voces.
  - **Canales:** WhatsApp, Llamadas del agente, Teléfono del equipo y Campañas.
  - **Tus clientes** y **Tu equipo**, sueltos, después de Canales.
  - **Developers:** API keys y Uso de la API.
  - **Cuenta:** Números (`/account`) y Plan.
- **Admin:** administra la plataforma en `/admin/*` (al iniciar sesión va siempre ahí). Su menú:
  Reportes, Conversaciones, Mensajes, Chat web, Agentes (solo lectura, de todos los clientes), Uso de la API, Clientes, Números,
  Tiers, Cobros, Usuarios, Legales (cada versión de las condiciones y de la privacidad, con su texto, huella y
  aceptaciones) y Sistema. Lo demás (agentes, herramientas, WhatsApp, contactos, campañas, equipo...) no está
  en su menú: para operarlo **entra como el cliente** y ve su panel tal cual (ver [Entrar como un cliente
  (soporte)](#entrar-como-un-cliente-soporte)).

Las pantallas del panel del cliente son las mismas para todos: no tienen selector de cliente ni columnas o
acciones "solo admin". La pestaña **Prompt**, el slug y **Ver prompt** del agente los ve todo cliente.

## Primer ingreso

1. El primer admin lo crea `make migrate` con `ADMIN_EMAIL` y `ADMIN_PASSWORD` de `.env`. Otro admin
   o cambio de clave: `make create-admin EMAIL=...`.
2. Entrar en `/login` con ese email y clave. La sesión dura `AUTH_TOKEN_HOURS` (12 h). Con 5 intentos
   fallidos en 15 min desde la misma IP para el mismo email (o 10 para el email desde cualquier IP, o 20
   desde la IP con cualquier email), el login se bloquea un rato.
3. Arriba a la derecha: Salir. **Salir cierra todas tus sesiones**, también las de otros navegadores;
   cambiar la clave también.
4. Un usuario de cliente **sin agentes** ve el asistente de primera vez a pantalla completa, sin el menú
   ([`features/PRIMERA_VEZ.md`](features/PRIMERA_VEZ.md)): elige el rubro (y el sitio, opcional) y una de seis voces
   con retrato (▶ dice la apertura con el nombre de su empresa), y **Crear mi agente con <voz>** lo deja en
   **Inicio** con el agente listo. Plan y Mi perfil se abren igual (para pagar el plan elegido en el registro). El
   admin que entró como el cliente ve el panel.
5. **Inicio** (`/inicio`) es la pantalla de entrada del cliente: una tarjeta por agente con **Hablarle ahora**
   (llamada por el navegador, con subtítulos, sin salir del panel), **Llamame** (el agente llama al celular
   verificado por WhatsApp; 3 llamadas y 5 minutos de prueba en total, que no gastan minutos del plan) y
   **Editar**; **Crear otro agente**; los próximos pasos, las últimas conversaciones y, si el plan incluye
   conocimiento, la tarjeta **Conocimiento** con el contador de preguntas pendientes y **Revisar pendientes**.
6. El pop-up de bienvenida (`WelcomeModal`: qué es la plataforma y los videos de YouTube) lo ve el usuario de un
   cliente que ya tiene agentes la primera vez que entra; el asistente lo marca como visto. Al cerrarlo no vuelve
   a aparecer en ningún dispositivo (`users.welcomed_at`).

## Entrar como un cliente (soporte)

Para dar soporte o trabajar con los agentes de un cliente (también los propios, del cliente `atentina`), el
admin no se loguea con otro usuario: entra al panel del cliente.

- **Cómo entrar:** **Entrar como el cliente** en su ficha (Clientes), o **Abrir como el cliente** en una fila de
  Agentes y en el detalle de una conversación (abre ese agente o esa conversación).
- **Qué se ve:** el panel del cliente tal cual (menú, marca blanca si tiene, y lo que su plan incluye), con la
  marca **soporte** en el encabezado. Se puede hacer todo lo que hace el cliente: crear agentes, herramientas,
  conectar WhatsApp, cargar contactos, lanzar campañas. No queda registro aparte de lo que se hace.
- **Plan, pagos, datos fiscales y perfil:** solo lectura (pagar, cambiar de plan, aceptar condiciones y editar el
  perfil dan 403 `support_read_only`).
- **Salir:** **Volver a administración**, en el encabezado, es la única forma. El cliente activo es **por
  pestaña**: sobrevive a una recarga, y cada pestaña puede estar en otro cliente. Abrir `/admin` en esa pestaña
  lleva al panel del cliente.
- **Vista previa de la marca blanca** (ficha del cliente, pestaña Marca blanca): abre otra pestaña entrando
  como el cliente, con el borrador de la marca.
- **Por API:** el header `X-Atentina-Client: <client_id>` con la sesión del admin.

## Puesta en marcha de un cliente nuevo (admin)

Orden recomendado: **tier → cliente → agente → número → usuario**. Tier, cliente, números y usuarios se hacen
en `/admin`; los agentes, las herramientas, WhatsApp y el resto, **entrando como el cliente** (arriba).

### 1. Crear o elegir un tier (Tiers)

**Tiers > Nuevo tier**: nombre, descripción y límites, en secciones. Un campo numérico vacío significa
ilimitado y 0, que el plan no lo incluye. La lista de tiers muestra solo nombre, precio, simultáneas, minutos (de la bolsa unificada o los dos topes), números y clientes; el resto se ve en **Editar**.

| Sección | Campo | Qué limita |
|---|---|---|
| Llamadas | Simultáneas | Llamadas en curso a la vez, de cualquier modalidad (incluye pruebas y loadtest). |
| Llamadas | Por hora, por día, por mes | Llamadas (entrantes y salientes juntas) que se pueden empezar en la hora, el día o el mes calendario (hora de Buenos Aires). No cuentan las rechazadas ni las de prueba o loadtest. Son independientes: alcanza con agotar una. |
| Minutos, números, links y equipo | Bolsa unificada / Dos bolsas | Por defecto, **Minutos del plan** (`call_minutes`): una sola bolsa por mes calendario de la que salen las entrantes, las web, las salientes, las directas y los tramos de derivación. Con **Dos bolsas**, los minutos se separan en entrantes y salientes (`inbound_minutes`/`outbound_minutes`) y `call_minutes` se conserva para volver. Cada llamada se cuenta por minuto iniciado, sin fracciones: 12 s = 1 min, 61 s = 2 min. |
| | Números | Números de teléfono asignados al cliente. |
| | Links (uno por agente) | Links para llamar ([`features/LINK_LLAMADA.md`](features/LINK_LLAMADA.md)). |
| | Personas del equipo | Personas a las que el agente puede derivar y que atienden el teléfono del equipo. |
| API de inferencia por mes | Tokens de entrada / salida del LLM, minutos de TTS y de STT, pedidos por minuto | El uso por API key y, en los minutos de TTS y STT, también lo de Texto a voz y Transcribir del panel ([`API_INFERENCIA.md`](API_INFERENCIA.md)); no los agentes. |
| Campañas y agenda | Canales de campañas | WhatsApp, llamadas, las dos o ninguna. |
| | Campañas por mes | Campañas que puede iniciar en el mes (cuenta al salir de borrador; cancelar no devuelve el cupo). |
| | Contactos por campaña, Llamadas simultáneas por campaña | Destinatarios de una campaña y concurrencia de una de llamadas. |
| | Contactos en la agenda | Contactos activos (los archivados no cuentan). |
| | Seguimiento por WhatsApp | Escribirle por WhatsApp a quien no atendió una llamada de campaña. |
| | WhatsApp | Conectar números y que el agente atienda sus mensajes y llamadas. |
| | Agente propio | Que el cliente conecte su agente (su endpoint) y Atentina le ponga la voz y el teléfono. |
| | Llamadas directas (teléfono del equipo) | Que las personas llamen desde el panel y el equipo atienda las entrantes de un número. Apagado (el Free), esas pantallas muestran el aviso de plan y las entrantes de un número del equipo van a su agente. La saliente además necesita minutos del plan. |
| | Marca blanca | El panel con el logo y los colores del cliente (se configuran en su ficha). |
| | Reportes completos | Resultados, Mensajes, Transferencias, Reparto y Campañas; sin esto, solo Resumen y Llamadas. |
| WhatsApp por QR (no oficial) | Números por QR | Cuentas de WhatsApp vinculadas por QR (`max_wa_qr_accounts`). 0 (el valor de un tier nuevo): el plan no lo incluye y no se ofrece conectar por QR; vacío: sin tope. |
| Herramientas de los agentes | Herramientas | Cuántas (0: no incluye). |
| | Herramientas de código | Además de llamar a una API, una función en JavaScript. |
| | Entradas de conocimiento | Entradas de la base de conocimiento (`max_knowledge_entries`). 0 (el valor de un tier nuevo): el plan no lo incluye; vacío: sin tope. |
| | Espacio para imágenes y videos (MB) | Lo que pueden ocupar las imágenes y videos que devuelven las herramientas (`media_storage_mb`). 200 en un tier nuevo; vacío: sin tope; 0: no incluye. |
| Venta por el dashboard | Precio por mes ($) | Vacío: no se vende por el dashboard; 0: gratis (el del registro). |
| | Orden | Orden en la pantalla Plan (menor primero). |
| | Público | Se ofrece en el registro y en la pantalla Plan. |
| | Interno (Atentina) | Ver abajo. |

Al cambiar lo que incluye un tier, actualizar la tabla de planes de la landing (`/desarrolladores/docs/api` y
`/desarrolladores/docs/mcp`) y las tarjetas de `landing/src/data/site.ts`.

- **Interno (Atentina):** switch para el tier de nuestras cuentas (`tiers.internal`): no se ofrece como plan
  (ni en el registro ni en Plan) y no cuenta en las estadísticas de la plataforma.
- **Editar:** los cambios rigen en el acto, también para el mes en curso.
- **Bajar el tope de números:** no se puede si algún cliente de ese tier ya tiene más asignados.
- **Sacar un canal de campañas:** las campañas en curso o programadas de ese canal, de los clientes del tier,
  pasan a Pausada con el motivo. Lo mismo al cambiar a un cliente de tier.
- **Borrar:** solo si el tier no tiene clientes.

### 2. Crear el cliente (Clientes)

La lista arranca con las altas más nuevas; un clic en una columna ordena por ella y otro invierte el orden. El filtro
**Plan** muestra todos, los **Pagos** (plan pago activo o en gracia, con la marca "Pago") o los de un tier. Un cliente
puesto a mano en un tier con precio, sin suscripción, no cuenta como pago.

**Clientes > Nuevo cliente**: nombre, slug (se arma del nombre; minúsculas, números y `_`), tier y el
email de su primer usuario (con el nombre, opcional, para el saludo). Se crea ese usuario, sin clave, y
le llega un email de Atentina con el plan contratado y un link para crear su clave (vale 72 horas y se usa
una sola vez). Si el aviso dice que no se pudo mandar, o el link venció, **Usuarios > Reenviar invitación**
(el sobre de la fila). Te lleva a la ficha del cliente, con **Entrar como el cliente** arriba a la derecha y
estas pestañas: Consumo y datos, Números, Agentes, Usuarios, Modelos, API keys y Marca blanca.

- **Consumo y datos:** el mismo consumo que ve el cliente en Reportes > Consumo, con selector de mes (llamadas activas contra el tope,
  minutos del plan (o entrantes y salientes en el modo separado), números usados, y las llamadas de la hora, el día y el mes si el tier tiene tope),
  el consumo de **síntesis, transcripción y LLM** del mes contra el tier (tokens de
  entrada y salida del LLM, minutos de transcripción y de síntesis, que suman la API y el Estudio, pedidos por minuto y el desglose
  por key, con una fila Estudio al final; no incluye lo que consumen los agentes integrados), los **datos de registro** (empresa, y nombre, email y celular
  del primer usuario, con si verificó el celular; rubro y sitio si los dio en el asistente de primera vez; fecha y
  origen del alta) y los datos del cliente:
  - **Cambiar el tier:** se rechaza si el tier nuevo permite menos números de los que tiene. Los ajustes del cliente se conservan.
  - **Ajustes de límites:** para darle algo distinto a un solo cliente sin tocar su tier (que comparten otros) ni
    armar uno nuevo (entre los límites está **Números por QR**, en el grupo WhatsApp). **Nuevo ajuste**: elegí el límite (con bolsa unificada, el de minutos es **Minutos del plan**), si **suma** al del tier (ej. 10 minutos más, una línea más) o lo
    **reemplaza** (un tope propio; vacío = ilimitado), la cantidad, la vigencia (permanente, solo este mes o hasta una
    fecha) y un motivo. El modal muestra cómo queda ("Hoy: 100 min → 110 min"). Rige desde ya y los vencidos dejan de
    aplicar solos. Varios ajustes del mismo límite se suman. En la lista de clientes aparece "Ajustado". Quitar un ajuste
    o bajar un tope de números se rechaza si el cliente ya tiene más números de los que quedarían. El cliente ve el
    límite resultante en su consumo, sin distinguir el origen.
  - **Activo:** apagarlo impide hacer y recibir llamadas; las entrantes escuchan un aviso y se cortan.
  - **Borrar:** solo si el cliente no tiene conversaciones; si tiene, desactivalo.
- **Números**, **Agentes**, **Usuarios**, **Modelos**, **API keys** y **Marca blanca**: ver abajo.

### 3. Crear el agente (Agentes)

Entrando como el cliente, **Agentes > Nuevo agente**: nombre, slug (opcional), descripción y **punto de partida** (no se
elige motor: hay uno solo desde el 26-oct-2026): el **asistente básico** (atiende, responde con la
base de conocimiento y, si no puede, toma nombre y contacto), una **plantilla por rubro** (salud, gimnasio,
inmobiliaria, gastronomía, cobranzas, con datos de ejemplo en la base de conocimiento) o **en blanco** (un prompt
con los títulos para completar y un primer mensaje). Las plantillas ya traen el nombre de la empresa. Te lleva a la pestaña **Prompt** para completarlo.

El detalle del agente tiene pestañas. Cinco de ellas (Prompt, Análisis, Herramientas, Voz y canales y
Modelo) editan la misma definición: comparten el borrador y la barra de arriba (versión, estado de la
validación, **Descartar** y **Guardar versión nueva**), así que cambiar de pestaña no pierde nada y guardar
lleva lo de todas. Cada una responde una pregunta: qué dice, qué obtiene, qué puede hacer, cómo suena y
quién piensa. Cada pestaña tiene su URL: `/agents/<id>` abre Prompt y `/agents/<id>/<pestaña>` las demás
(`datos`, `herramientas`, `voz`, `modelo`, `versiones`, `evals`, `probar`, `link`, `chatweb`); un `?tab=` viejo
se ignora. Las ve igual el cliente y el admin que entró como él (ver [Agentes (cliente)](#agentes-cliente)). El
admin, en **Agentes** de `/admin`, ve los de todos los clientes en solo lectura (cliente, nombre, slug, versión, voz
y fecha, con filtros por cliente y archivados); **Abrir como el cliente** lo abre para editarlo.

- **Prompt:** qué dice. Es lo que recibe el modelo.
  - **Agente:** nombre e idioma.
  - **Prompt:** el texto que va tal cual al modelo, con los títulos `#` (`# Identidad`, `# Objetivo`,
    `# Cómo conversar`, `# Información`, `# Límites`) y las variables `{{nombre}}`. Al tipear `{{` aparece la
    lista: las declaradas en **Variables**, las que asigna el pre-call y las del sistema (`{{today}}`,
    `{{call.phone}}`, `{{channel}}`…); seguir tipeando filtra, y Enter, Tab o clic insertan `{{nombre}}` completo.
    Una variable sin fuente declarada se marca en naranja: puede venir del pedido de la llamada, del contacto o
    del pre-call. Tope 40.000 caracteres (el contador avisa, no corta).
  - **Canales:** (no con tu propio agente) un texto por canal (**Llamada**, **WhatsApp**, **Chat web**) que va antes
    del prompt según dónde ocurre la conversación. Literal, sin `{{variables}}`, tope 2.000. Un agente que no lo
    trae muestra el sugerido de la plataforma y no cambia hasta que se edita; vacío no agrega nada;
    **Restaurar texto sugerido** lo vuelve a poner. Deshabilitado hasta que carga el catálogo.
  - **Primer mensaje:** lo primero que dice en una llamada (por WhatsApp entrante escribe primero la persona), con
    las mismas variables y tope 1.000. **Pregenerar el audio del primer mensaje** lo sintetiza entero al guardar
    (no se pregenera si el texto tiene variables: cambia en cada conversación) y **Espera antes del primer
    mensaje (ms)**.
  - **Variables:** nombre (minúsculas, números y `_`), descripción y valor por defecto, en el orden en que se
    agregan. Son los "Default Dynamic Variables": no se agregan solas al prompt, se sustituyen donde el prompt las
    nombra. Debajo avisa, sin bloquear, las que los textos usan y no están declaradas (**Declarar** agrega la fila)
    y las declaradas que ningún texto nombra. El orden de las fuentes es: valor por defecto, contacto o columna de
    la campaña, pedido de la llamada (`variables` de `POST /calls` o `/conversations`), pre-call y herramienta.
  - **Ver prompt** (en la barra): «Lo que recibe el modelo» con lo que está en pantalla, por llamada, WhatsApp o chat web: el prompt de
    sistema, las herramientas (de la plataforma o tuyas, con descripción y parámetros plegados; con las áreas de derivación) y el
    protocolo de la plataforma del canal, de solo lectura.
- **Análisis:** qué obtiene al terminar. Una llamada guiada saca los datos y el resumen; sin análisis el
  agente no extrae nada.
  - **Escribir un resumen de lo hablado:** un párrafo para el detalle y las herramientas
    (`{{call.summary}}`). Prendido, **Instrucciones del resumen** (texto sugerido editable, tope 2.000; vacío no
    agrega nada).
  - **Prompt del análisis:** el system message del extractor (rol + instrucciones), completo y editable, con el
    mismo editor de la pestaña Prompt (tipeá `{{` para insertar una variable). Vacío usa el de la plataforma,
    que se muestra como valor del editor; al editarlo, el agente deja de seguirlo, y **Restaurar el predeterminado**
    (con texto propio) lo vuelve a dejar en blanco. **Partir del predeterminado** aparece solo con instrucciones viejas.
    Los datos (`CAMPOS`, `VARIABLES`, `CONVERSATION`, `KNOWN FIELDS`), el esquema y, con el resumen activo, la frase
    que lo pide los sigue agregando la plataforma. Tope 20.000 caracteres. Un agente con **instrucciones** de una
    versión anterior muestra un aviso con **Traer al prompt** (las compone con el de la plataforma y al guardar
    migran); mientras el prompt quede vacío, guardar sin tocar nada conserva esas instrucciones tal cual.
  - **Datos:** etiqueta, nombre interno, tipo (texto, número, sí o no, opción de una lista, email, email o
    teléfono, teléfono) y descripción. El orden de las filas es el del análisis; el nombre interno es la clave
    que usan las herramientas (`{{fields.nombre}}`).
  - Con tu propio agente no hay análisis de Atentina: lo hace el agente del cliente, que cierra con
    `end_call` (con `motivo` avisa si fue fuera de tema).
- **Herramientas:** qué puede hacer además de hablar.
  - **Herramientas:** las herramientas del cliente (las de **Herramientas**: llamadas a una API o código), las **vueltas con herramientas por turno** (vacío: 3) con el **mensaje al llegar al tope**, y los **Secretos** que usan sus herramientas: **Del cliente** (cargados en Agentes > Secretos), **Propio** (un valor solo de este agente, que pisa al del cliente) o **Falta** (con **Cargar valor**). Para que el agente confirme con la persona antes de usar una herramienta, se escribe en su descripción (**Qué hace y cuándo usarla**); el modelo decide, la plataforma no confirma.
  - **Conocimiento** (si el plan lo incluye; no con tu propio agente): las bases de la empresa que el agente consulta antes de responder con `search_knowledge` ([`CONOCIMIENTO.md`](features/CONOCIMIENTO.md)). Elige una o más bases del cliente (hasta 10; sin ninguna, el agente no busca y no se guarda el bloque); **Cuándo buscar** (texto sugerido editable, tope 300; vacío deja solo la descripción de la herramienta), **Cuándo mandar fotos y videos** (visible si alguna base elegida tiene medios; texto sugerido editable, tope 300; vacío deja solo la descripción de `send_media`; solo WhatsApp y chat web), **Resultados por búsqueda** (1 a 5, vacío 3) y **Registrar las preguntas sin respuesta (huecos)** (necesita el análisis al terminar: sin resumen ni datos queda deshabilitado), con **Base sugerida para los huecos** (vacío: la primera de las bases del agente) e **Instrucciones de los huecos** (texto sugerido editable, tope 2.000). Una base borrada avisa y se puede sacar antes de guardar.
  - **Derivación a personas:** las áreas del cliente (de
    **Tu equipo**, con su horario; si no tiene, un link para crearlas). **Puede pasarle llamadas** habilita cada área
    (hasta 10) y abre **Cuándo pasarla**, el criterio para el agente (vacío = la descripción del área). Un área
    inactiva queda marcada, pero el agente no la ofrece. Con alguna área, **Música de espera** (prendida por
    defecto): tema (**Música de espera estándar** o los que haya en el servidor) y volumen (5 a 100 %). Sin áreas
    marcadas no se guarda nada de esto. **Resumen para el equipo** (con alguna área): el texto sugerido que se le
    pide al modelo para el resumen que recibe la persona; editable (tope 2.000), vacío deja solo el formato de
    respuesta. Por WhatsApp de texto el agente solo deriva a las áreas que tienen una plantilla o un texto de rotación
    de WhatsApp (ver [Tu equipo](#tu-equipo-team)).
  - **Antes y después de la conversación** (también con «Tu propio agente»): dos herramientas del cliente que corre la
    plataforma sola, sin que el modelo las vea ([`HERRAMIENTAS.md`](features/HERRAMIENTAS.md#workflows-antes-y-después-de-la-conversación)).
    **Antes de la conversación** corre apenas entra la llamada o el chat (por ejemplo, buscar a la persona por su
    teléfono, `{{call.phone}}`) y lo que devuelve llega al agente como datos del contacto, según cada valor esté para
    mostrar u ocultar; **Tiempo máximo de espera** (ms): si no responde, la conversación sigue sin esos datos.
    **Después de la conversación** corre una sola vez y se reintenta si falla la conexión (por ejemplo, registrar un
    cobro); tiene que ser una API que no sea de solo lectura (GET). **Cuándo corre**: cuando una persona del equipo
    acepta la derivación o siempre, al terminar la conversación; con la primera y sin áreas de derivación, avisa que nunca
    va a correr. Solo se ofrecen herramientas con todos sus valores fijos.
- **Voz y canales:** cómo suena y por dónde atiende.
  - **Voz:** tarjetas con las voces (filtro por mujeres u hombres); al lado, la prueba con la voz elegida, con el primer mensaje como texto (editable). El audio pregenerado y la espera están en **Primer mensaje**. **Grabar audio**: un WAV por mensaje de cada llamada (telefónica o de WhatsApp; el cliente y el agente por separado), localmente en el servidor; con **Avisar que la llamada se graba**, el agente lo dice antes del saludo. **Ventana de contexto en WhatsApp (minutos)**: minutos sin mensaje del contacto para que la próxima conversación arranque en limpio, sin el historial anterior; vacío usa el default del servidor (1440 min = 24 hs).
- **Modelo:** quién piensa.
  - **Tu propio agente:** prendido, contesta el agente del cliente (su endpoint compatible con OpenAI, por una conexión de **Modelos**) y Atentina pone la voz y el teléfono; se ocultan **Herramientas**, **Conocimiento**, **Modelo de lenguaje**, **Prompt**, **Variables** y los datos del análisis ([`LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md)). Es una opción del agente, no un motor aparte.
  - **Modelo de lenguaje:** el de Atentina o los proveedores del cliente por etapas, con sus parámetros; el **Análisis** puede extraer con otro modelo.
- En las cinco pestañas de edición:
  - **Validación:** se valida mientras editás; los errores aparecen arriba y, al hacerles click, te
    llevan a la pestaña y al campo.
  - **Guardar:** crea una **versión nueva**, o avisa "Sin cambios" si no cambió nada. Las llamadas en
    curso siguen con la versión con que empezaron.
  - `id` y `version` los pone la app (el slug y el número de versión): no hace falta tocarlos.
  - Si salís del agente con cambios sin guardar, avisa.
- **Versiones:** historial con fecha y autor. Podés ver el JSON de cualquier versión, compararla con
  la vigente y **Restaurar**, que guarda esa definición como versión nueva.
- **Probar:** hablarle o escribirle, antes de ponerlo a atender.
  - **Número de quien llama (simulado):** opcional, E.164. Llega al prompt y a las herramientas como `{{call.phone}}`;
    no se llama a ese número. Vale para **Hablar** y para el chat. Un número
    inválido muestra el error y no empieza la prueba.
  - **Valores de prueba:** una fila por variable declarada o usada, prellenada con su valor por defecto (las usadas
    sin declarar, vacías), y **Agregar** para otras. Se mandan como `variables` al empezar la conversación o la
    llamada de prueba, así se prueba el prompt con datos reales; se recuerdan por agente en la pestaña. Las del
    sistema no se cargan (las pone la plataforma).
  - **Aviso amarillo:** si el agente tiene herramienta automática antes o después de la conversación, avisa que
    las pruebas la ejecutan de verdad (si registra algo o cobra, lo hace); por texto, la de después corre al terminar
    o a los 10 minutos sin mensajes.
  - **Hablar:** el mismo modal de Inicio (llamada de prueba por el navegador, con micrófono y subtítulos),
    con ese número. Deshabilitado si el agente está archivado. Si el agente deriva a una persona, el modal muestra
    el progreso: a quién se llama ("Llamando a Ana (Ventas)"; "Si nadie atiende: Ana" si es esa persona), la fase
    con su contador (marcando, sonando, contándole el caso, esperando que marque 1), los intentos anteriores con su
    resultado y, al final, "Conectado con…" o "No se pudo derivar" con el total y el desglose por persona
    ([`HandoffProgress`](../web/src/components/HandoffProgress.tsx)). Se oculta al cortar. En Inicio no aparece.
  - **Conversación por texto:** chateás con el agente sin voz. Los datos aparecen al terminar la
    conversación; las llamadas a herramientas se ven en la traza de cada respuesta (argumentos, estado,
    tiempo y resultado).
  - El link para llamar tiene su pestaña (**Link para llamar**: nombre, imagen, límites, pausar, regenerar) y no
    lleva número simulado.
  - El chat web tiene la suya (**Chat web**: dominios permitidos con su validación, código para pegar y
    "Copiar instrucciones para mi desarrollador", apariencia con vista previa en vivo, pausar, regenerar el código,
    borrar, y el uso del mes y el último sitio que lo vio).

En la lista de Agentes, la columna **Probar** abre esta pestaña del agente (`/probar?agent=<id>` y `/probar`
redirigen a la pestaña Probar y a la lista), y la columna **Publicado en** muestra con íconos y tooltip dónde atiende
el agente (número, WhatsApp, link para llamar y chat web).

Arriba, **Editar** (nombre y descripción), **Archivar/Desarchivar** y **Borrar**:
- Un agente archivado no se puede usar en llamadas nuevas y queda en el historial.
- Borrar solo se puede si el agente nunca tuvo conversaciones; si tuvo, archivalo.
- Agentes > **Incluir archivados** los muestra en la lista.

### 4. Números de teléfono (Números)

Los números los provee Anura. El flujo es: **cargar al inventario → asignar a un cliente → elegir el
agente**.

1. **Números > Cargar números:**
   - Pegás los números, uno por línea o separados por coma, en E.164 o con espacios y guiones
     (`+54 351 700-3976`), con etiqueta y proveedor (default `anura`).
   - La vista previa cuenta válidos, inválidos y repetidos. Al cargar, muestra cuántos entraron y los
     salteados con el motivo.
   - Los números de Anura van como `+54` + 10 dígitos, sin el 9 de celular (ej. `+543517003976`).
2. **Asignar** a un cliente, desde Números o desde la ficha del cliente (pestaña Números > Asignar
   número, que elige entre los libres):
   - Los clientes sin lugar en su tier aparecen deshabilitados.
   - Desde Números se puede elegir el agente en el mismo paso; desde la ficha del cliente se elige
     después, en la fila del número. Un número asignado arranca en **Agente** y atiende apenas se le
     elige el agente en la columna **Quién atiende**; sin agente no atiende nadie. **No lo dejes sin agente.**
3. **Quién atiende:** en la columna **Quién atiende** de cada fila (Números, ficha del cliente o la
   pantalla Números del cliente) hay tres opciones: **Agente**, **Equipo** y **Agente y equipo**. Con **Agente**
   aparece el desplegable con los agentes del cliente; con **Equipo**, sus personas; **Agente y equipo** abre el
   editor para elegir el agente, el porcentaje y el tope (ver abajo). Pasar a **Equipo** un número sin personas abre el
   editor (lápiz de **Editar**, sección **Quién atiende las entrantes**) para elegirlas, y con un plan sin
   llamadas directas no se puede elegir Equipo. Lo puede cambiar el admin o el propio cliente.
   - **El agente:** elegís el agente del cliente que atiende las entrantes a ese número (el selector también
     está directo en la fila). El agente puede derivar al equipo con sus áreas, como siempre.
   - **El equipo** (planes con llamadas directas; en el Free queda deshabilitado y se explica por qué): atienden
     personas, sin agente, y la llamada se graba. Se configura acá mismo:
     - **Personas:** las de Tu equipo, en el orden en que suenan (**Agregar persona al número**, **Quitar del
       número**); al menos una. Cada una muestra por dónde le puede sonar: su teléfono, «Teléfono IP», "Solo en el
       panel" (tiene usuario del panel pero ningún teléfono), "Solo en el teléfono" o "No le puede sonar".
     - **A quién se llama primero:** **En orden** (siempre empieza por la primera persona de la lista) o
       **Rotativa** (en los teléfonos empieza por la siguiente a la última que atendió, es decir, marcó 1; el panel
       suena a todas a la vez y no rota). La fila lo muestra como "· rotativa".
     - **Suena primero:** **En su teléfono** (llama al teléfono de cada persona, en orden, y si ninguna atiende suena en
       el panel a las que están Disponibles) o **En el panel** (suena a todas las Disponibles a la vez y, si nadie
       atiende, llama a los teléfonos en orden). Sirve un celular o un fijo; un interno de una central no se puede marcar.
     - **Conectar al atender** (apagado por defecto): en los teléfonos, la llamada se conecta apenas atienden, sin mensaje
       ni tecla, y no reconoce contestadores (un buzón o el IVR de una central queda conectado con quien llama). Es para
       destinos que siempre atienden, como una central. En el panel atender es un clic y no cambia. La fila lo muestra
       como "· conecta al atender".
     - **Música mientras suena** (prendido por defecto): apagado, quien llama espera en silencio hasta que atiendan. La
       fila lo muestra como "· sin música".
     - **Timbre por persona:** de 5 a 60 s (20 por defecto) antes de pasar a la siguiente. Con reintentos y sin
       **Conectar al atender**, ojo con pasar de ~33 s: el buzón de un celular atiende y cuenta como llamada saliente.
     - **Horario (opcional):** por día, igual que en las áreas de Tu equipo.
     - **Volver a intentar** (en **Si nadie atiende**; **No, pasar al respaldo** por defecto): **Durante 1, 2, 3 o 5
       minutos**. Si da ocupado o no atiende (todo lo que no conecta), le avisa a quien llama, lo deja en espera y vuelve
       a llamar a todas las personas, en orden. Aparecen **Cada** (la espera con música entre intentos: 15 s, 30 s por
       defecto, o 1 minuto) y el **Aviso de espera** (se dice una vez; vacío usa el de siempre, 500 caracteres). La
       espera gasta minutos del plan y ocupa una línea de la cuenta. Al terminar, o fuera de horario, se aplica el
       respaldo de abajo. La fila lo muestra como "· reintenta 3 min cada 30 s".
     - **Si nadie atiende o es fuera de horario** (con reintentos, **Si sigue sin atender, o fuera de horario**): **Pasa al agente** (el **Agente de respaldo**, que arranca
       sabiendo que nadie del equipo contestó), **Llama a una persona** (la **Persona**, con teléfono o teléfono IP,
       activa y que no esté en el número: se la llama una vez, con la tecla, la música y el conectar al atender del
       número; si no atiende, deja un mensaje y graba), **Deja un mensaje y graba lo que dice quien llama** o **Dice el
       mensaje y corta**; en estos dos, el **Mensaje** es opcional (vacío usa el de siempre).
   - **Pasar todas las llamadas a una central telefónica** (sin whisper ni "marcá 1", grabada y transcripta): el plan
     con llamadas directas y minutos del plan y las condiciones aceptadas; en Mi cuenta, **Avisar que la llamada se
     graba** apagado; en Tu equipo, una persona "Central" con el teléfono de la central, sin usuario del panel ni
     WhatsApp; en el número, **El equipo** con esa persona, **Suena primero En su teléfono**, timbre de 20 a 30 s,
     **Conectar al atender** prendido, **Música mientras suena** a gusto, sin horario y respaldo **Deja un mensaje y
     graba lo que dice quien llama** con el mensaje que quieras. Si la central da ocupado o no atiende y querés que
     espere: **Timbre por persona** 60 s, **Volver a intentar** "Durante 3 minutos" **Cada** "30 s", **Aviso de espera**
     "En este momento no podemos atenderle. Por favor, espere en línea." y respaldo **Dice el mensaje y corta** con
     "No lo hemos podido conectar. Por favor, vuelva a intentar más tarde." Las líneas de la central se desvían a este número;
     la línea que marcamos no puede desviarse de vuelta (la entrante de ese número se rechaza). Ver
     [EQUIPO_TELEFONIA](features/EQUIPO_TELEFONIA.md). Para repartir entre el agente y la central, el agente del número
     necesita un área que derive a la central (el escape): se configura en el agente, no en el número.
   - Con el equipo elegido y el cliente sin las condiciones nuevas aceptadas (ver Problemas frecuentes), la
     entrante va al agente del número.
   - **Agente y equipo** (planes con llamadas directas): un porcentaje de las entrantes va al agente del número y el
     resto al equipo, por sorteo independiente en cada llamada. Se elige el **Agente del reparto**, el **Porcentaje al
     agente** (1-100; botones de 5, 10, 25, 50, 75 y 100) y un **Tope a la vez del brazo agente** opcional (1-50; vacío,
     sin tope). **Empezar experimento nuevo** pide confirmación y separa el análisis desde ahí: no cambia el sorteo ni
     el porcentaje. El editor muestra la etiqueta del experimento y desde cuándo corre. La fila dice "30 % al agente"
     (y el tope, si tiene). Para volver al equipo, elegí **Equipo** (deja el porcentaje en 0). El resultado se lee en
     **Reportes > Reparto**.
   - **Grabar la llamada completa** (al final del editor, con el agente o el equipo; apagado por defecto): guarda el
     audio entero de las llamadas por teléfono del número, de quien llama y de quien atiende, como respaldo. No incluye
     el link para llamar, la prueba del panel ni WhatsApp. La fila dice "Graba la llamada completa"; liberar el número
     la apaga. El audio aparece en el detalle de la conversación (ver Conversaciones) unos segundos después de cortar.
4. **Liberar:** devuelve el número al inventario, sin cliente ni agente, y sus entrantes dejan de
   atenderse. **Borrar:** solo los libres.

Al **cargar o borrar** números, la app los agrega o quita sola del trunk entrante de LiveKit, en
caliente: no hay que reiniciar nada ni se cortan llamadas.

**Varios números en la misma cuenta de Anura:** cada entrante va al agente del número marcado (Anura
manda el número en la llamada, verificado el 29-sep-2026). Si no llega un número válido, va al número
principal de la cuenta (`ANURA_DID`). Ver [`TELEFONIA_ANURA.md`](TELEFONIA_ANURA.md).

### 4b. WhatsApp (entrando como el cliente)

El cliente conecta sus números solo (ver [WhatsApp (cliente)](#whatsapp-cliente)). Para ver los de un cliente o
conectarle uno, el admin entra como el cliente. El **alta manual**, para números de nuestro portafolio (nuestra
WABA, con `WA_ACCESS_TOKEN`), la hace el admin entrando como el cliente: el botón y la columna **Token** solo
aparecen en soporte. En soporte también se editan, registran y ven las plantillas de esos números.

Conecta un número de WhatsApp Business a un agente del cliente. Responde texto y notas de voz: si el
contacto manda un audio, el agente lo transcribe y contesta con una nota de voz con la voz del agente
(ver [`WHATSAPP.md`](features/WHATSAPP.md)).

1. **WhatsApp > Alta manual** (en soporte): **Quién responde** (Agente o Dueño), agente que responde cuando el
   modo es Agente, **Phone number ID** y **WABA ID** (de Meta: WhatsApp → Configuración de la API; el ID, no el
   teléfono), número visible y nombre.
2. **Token:** vacío usa el del system user (`WA_ACCESS_TOKEN`). Uno propio solo para números de otro
   portafolio; no se vuelve a mostrar (la tabla dice "Propio" o "Global").
3. **Editar:** quién responde, agente por defecto, número visible, nombre y token. El agente nuevo vale para las
   conversaciones nuevas; las en curso siguen con el suyo. En un número con coexistencia y modo Agente, la ventana
   avisa "en este modo no respondas desde la app".
4. **Modo:** el badge debajo del agente dice **Agente** (contesta la IA; si el dueño escribe desde su app, sus
   mensajes entran a la conversación como "Dueño") o **Dueño** (la IA no contesta: lo atiende la persona y los
   mensajes quedan sin leer en el teléfono; las campañas siguen saliendo).
5. **Ruteo por contacto** (menú de la fila; solo en modo Agente): agrega uno o más agentes y, a cada uno, la lista
   de contactos que atiende (el WhatsApp con código de país, ej. `5493511234567`; Enter después de cada
   uno). Esos contactos los atiende ese agente en los mensajes y las llamadas de WhatsApp; los demás,
   el agente por defecto. Se ve debajo del agente ("N reglas por
   contacto"). En modo Dueño el ítem queda deshabilitado: los mensajes no se rutean.
6. **Desactivar:** los mensajes a ese número dejan de responderse. No hay borrado: las conversaciones
   lo referencian. **Activar** lo vuelve a habilitar.
   **Archivar** (solo Admin del cliente, al final del menú) saca el número de la lista: deja de atender, cierra las
   conversaciones abiertas y libera el número y el cupo; el historial queda en Mensajes y Reportes. No se deshace
   (el número se puede volver a conectar) y el agente que lo atendía ya no se puede borrar, solo archivar. La
   confirmación indica qué falta hacer en Meta o en el dispositivo según cómo se conectó. Si una campaña, un
   seguimiento o un área lo usa, responde 409 con el motivo.

Si el cliente está desactivado, sus números de WhatsApp tampoco responden.

### 5. Usuarios y API keys del cliente

- **Usuarios** (en el menú, o en la pestaña Usuarios de la ficha del cliente) > **Nuevo usuario**:
  - email, nombre, clave (10 caracteres o más) y rol;
  - rol **cliente**: hay que elegir el cliente y, en **Rol en el cliente**, si es **Admin** o **Usuario** (Admin
    por defecto);
  - rol **admin**: no pertenece a ninguno.

  La tabla muestra el celular del registro (y si está verificado), el rol en el cliente y el último ingreso. Desde
  ahí se editan el nombre, la clave, el rol y el estado activo, y se borra: borrar un usuario de cliente borra
  también su persona del equipo (sale de sus áreas). Desactivar corta su sesión en el acto. Nadie puede
  desactivarse ni borrarse a sí mismo, y el último Admin activo del cliente no se desactiva, baja de rol ni se
  borra (409 `last_admin`).
- **API keys** (pestaña **API keys** de la ficha del cliente, o **Developers > API keys** en el menú del cliente) > **Nueva API key**
  (en la ficha del admin, el consumo de la API está en **Consumo y datos**):
  - Se elige el **acceso**: *Llamadas y agentes* (`calls`) y/o los motores de la API de inferencia: *LLM*, *Transcripción (STT)*
    y *Síntesis (TTS)*.
  - La clave se muestra **una sola vez**, con botón para copiarla y ejemplos `curl` de lo que se eligió.
  - Va en `Authorization: Bearer vaas_...`. Con `calls` da acceso a los agentes (también crearlos y editarlos),
    números y llamadas de ese cliente (sus sistemas disparan llamadas con `POST /api/v1/calls`). Con `llm`, `stt` o `tts`
    llama a los motores, dentro de los límites del tier ([`API_INFERENCIA.md`](API_INFERENCIA.md)).
  - La pantalla **API keys** (título "API") muestra además el consumo del mes contra el plan (tokens, minutos, pedidos por minuto, y por key),
    la URL base y ejemplos.
- **Uso de la API** (`Developers > Uso de la API` del cliente y `/admin/inference-requests` del admin): cada pedido a
  la API de inferencia y cada prueba de voz (del panel, por API o MCP, y de la landing en el cliente Atentina),
  con fecha, origen, key, tipo, estado, duración y consumo, y los totales del filtro. Las pruebas de voz no se
  descuentan del plan. Filtros: API key, origen, tipo, estado, streaming y período; la del admin suma la columna y el filtro de cliente y los datos técnicos.
  Desde la tarjeta de consumo, **Ver los pedidos** abre esta pantalla filtrada por el cliente.
  - **Contenido:** los pedidos con contenido guardado tienen **Ver** (o se hace clic en la fila) y abren un panel
    con el pedido y la respuesta en JSON, el reproductor del audio enviado (transcripción) o generado (síntesis y
    pruebas de voz), **Descargar** y **Borrar contenido** (pide confirmación; el pedido y su consumo quedan). Una
    fila sin contenido dice «Sin contenido guardado» (apagado, vencido o borrado). Si el audio superó el máximo que se
    guarda, avisa que está cortado. El admin filtra por origen (Prueba de voz · landing) para revisar las pruebas
    de la landing, del cliente Atentina. Se configura en Mi cuenta (ver arriba).
  - **Revocar** la anula en el acto.

## Operación diaria

### Reportes (`/reports` del cliente y `/admin/reports`)

Estadísticas del negocio para decidir: cuánto te consultan, cuántas consultas terminan bien y si el plan
alcanza. En la navegación, arriba de todo.

- **Filtros (arriba):** período (últimos 30 días por defecto; los KPIs se comparan con el período anterior),
  agente, canal (llamadas, WhatsApp o web), línea y **Incluir pruebas** (apagado: las llamadas de prueba y los
  chats de la pestaña Probar quedan fuera). En `/admin/reports` se suma el selector de cliente, con **Todos**.
- **Pestañas:**
  - **Resumen:** consultas por día (llamadas y WhatsApp apiladas) con cuántas terminaron en una
    transferencia y KPIs (conversaciones, % de conversión con su "6 de 12", % derivadas,
    minutos con las llamadas finalizadas y fallidas, duración media).
  - **Consumo** (todos los planes): el estado de la cuenta en un solo lugar, del **mes de facturación** (con selector
    de mes; no depende de los filtros de período, y el admin elige un cliente). Arriba, una línea de estado:
    *Todo en orden*, *Cerca de un tope* (desde el 70 %) o *Llegaste a un tope*, y si los minutos van a pasar el
    tope al ritmo actual. Abajo, las barras de **Llamadas, minutos y chat web** (con la bolsa unificada, una barra de
    **Minutos del plan** con el desglose de entrantes y salientes, y la proyección a fin de mes; en el modo separado, las
    dos barras; además, llamadas simultáneas, por hora, por día y por mes, y números; y, si el plan incluye el chat web,
    sus widgets, conversaciones y turnos del mes y los chats a la vez: conversaciones y turnos cuentan para el aviso de
    cerca del tope; sin la función, el bloque no se muestra y aparece el aviso de plan) y, en una tarjeta aparte,
    **Síntesis, transcripción y LLM** (tokens de entrada y salida del LLM, minutos de transcripción y de síntesis
    de la API y del Estudio, pedidos por minuto, y el desglose por API key con la fila *Estudio* al final). No cuenta
    lo que consumen los agentes integrados (llamadas y WhatsApp).
  - **Llamadas:** por día y modo (con las **Directas** como serie propia), mapa de calor por día y hora, por línea
    y por agente, duración, cómo terminaron y llamantes nuevos o que vuelven. Si el equipo usó el teléfono:
    **Por tipo** (con el agente, directas que hace el equipo y entrantes que atiende el equipo: llamadas,
    minutos y duración media) y **Por usuario** (directas y entrantes atendidas de cada persona). Las del
    equipo cuentan como llamadas y minutos, no en conversión.
  - **Resultados:** conversión (completa, parcial o sin datos) por día y por agente, embudo, datos
    capturados por campo y comparación por versión del agente.
  - **Mensajes:** WhatsApp por día y hora, texto o nota de voz, entrega y estado de la cuenta.
  - **Transferencias:** pedidas, atendidas y no atendidas, por área y por persona del equipo.
  - **Reparto** (aparece si el cliente ya tuvo llamadas con reparto, aunque hoy ningún número reparta): compara los
    brazos del mismo experimento y porcentaje: llamadas, llamantes distintos, por qué cayó en cada brazo (sorteo, tope,
    agente o equipo no disponible), cómo terminaron, duración, cortes antes de 15 s, derivaciones y rellamadas en 24 h.
    Aparte, los llamantes que pasaron por los dos brazos. Filtra por **Número**
    y **Experimento**; sin recomendaciones ni umbrales.
  - **Campañas:** comparativo, embudo, motivos de no contacto y mejor horario.
  - **Técnico** y **Plataforma** (solo en `/admin/reports`; Plataforma, con cliente en Todos): latencia,
    herramientas, errores y tokens; clientes con alertas ("cerca del cupo" y "inactivo"), negocio y operación.
    No están en el panel del cliente, tampoco entrando como él.
- **Plan:** Resumen y Llamadas están en todos los planes. Resultados, Mensajes, Transferencias, Reparto y Campañas son
  de los planes con reportes completos: en el Free se ve el aviso con **Mejorar mi plan** y el panel
  atenuado. En `/admin/reports` se ven siempre.
- **Descargar CSV:** cada tabla o gráfico tiene su botón, con los datos tal como se ven con los filtros
  elegidos.
- El panel del cliente no muestra nada técnico (latencia, herramientas, errores internos): eso es de las pestañas de
  `/admin/reports`.

### Mensajes (`/mensajes` del cliente y `/admin/mensajes`)

- Chats de WhatsApp y mensajes que envía la plataforma (avisos al equipo, plantillas de campañas, ecos de la app si el
  número lo permite), en una lista por fecha, igual para el cliente y el admin (que además filtra por **Cliente**).
  Filtros de arriba, en la URL: **Número** (línea de WhatsApp), **Agente** (con **Datos del análisis**, ver Conversaciones; con
  un agente la lista trae solo chats y el texto vacío lo aclara) y **Período**; en la tabla, selects **Dirección**, **Tipo** y
  **Estado**.
- Columnas: **Fecha**, **Cliente** (solo admin sin filtro), **Dirección** (flecha verde hacia abajo: entrante; azul hacia
  arriba: saliente), **Tipo** (el propósito: Aviso de derivación, Campaña, etc.; Chat para las conversaciones),
  **Contacto**, **Número**, **Línea** y **Estado** (Activa/Cerrada para chats; Enviado, Entregado, Leído, Falló o No
  enviado; el error, en el tooltip).
- Un chat abre la conversación de siempre (su botón vuelve a Mensajes). Un saliente abre `/mensajes/{id}`: destinatario,
  número, línea, tipo, área, fecha, estado y error (código de Meta, o el motivo en español si no llegó a Meta), el link a
  la conversación de origen o a la campaña, y su texto en una burbuja: el `body` guardado en un texto por QR; una
  plantilla muestra el texto que llegó (encabezado, cuerpo con los valores y pie, leídos de la plantilla en Meta, con un aviso de
  que es el texto actual) y debajo, en chico, su nombre, idioma y un renglón `nombre: valor` por parámetro; si no se encuentra la
  plantilla o Meta no responde, solo esto último en la burbuja.
- Solo el admin de la plataforma tiene el borrar por fila, únicamente en los chats: confirmación y deshabilitado mientras
  el chat está **Activa**. Se borra el chat con sus mensajes; un saliente no se borra por fila.
- El Admin del cliente (y el admin) ve en los chats cerrados el ícono **Volver a correr el análisis**, igual que en Conversaciones y Chat web (menú de versión y confirmación). No aparece en chats **Activa**, sin análisis, con la extracción en cola ni en los salientes.

### Chat web (`/chat-web` del cliente y `/admin/chat-web`)

- Las conversaciones del chat embebible del sitio del cliente, de la más nueva a la más vieja, con los mismos roles que
  Conversaciones: el cliente ve las suyas; el admin ve todas o filtra por **Cliente**. Filtros de arriba, en la URL:
  **Agente** (con **Datos del análisis**, ver Conversaciones), **Estado** (En curso, Inactiva, Cerrada) y **Período**.
- Columnas: **Inicio**, **Cliente** (solo admin sin filtro), **Agente**, **Sitio** (el host donde se abrió), **Turnos**,
  **Duración**, **Estado** (verde En curso: abierta con un mensaje en los últimos 5 min; amarillo Inactiva: abierta;
  gris Cerrada) y **Datos** (Completos, Parciales o Vacíos: cuántos tomó el agente).
- La fila abre el detalle: agente y versión, sitio y página, inicio, último mensaje, turnos, duración, datos y cierre
  (sin mensajes, tope del plan, tope de mensajes o el widget se pausó/borró). La conversación se ve con el mismo
  `ChatView` del detalle de llamadas, con el switch de trazas ("Detalle técnico" para el cliente, "Salida del LLM" para
  el admin), y un panel con los datos tomados y el post-call. Los medios que devolvió una herramienta se ven bajo el
  mensaje del agente (imagen o video con su descripción; si venció o falta el archivo, **Imagen no disponible** o
  **Video no disponible**). Mientras el chat está en curso se refresca cada 5 s.
- La columna de acciones de la fila: volver a correr el análisis (Admin del cliente, con el chat fuera de **En curso**)
  y, para el admin de la plataforma, borrar el chat con confirmación (deshabilitado mientras está **En curso**). El
  detalle tiene el mismo re-análisis completo; no tiene borrar.
- Sin conversaciones: estado vacío con el link a Mis agentes para crear el chat y pegar la burbuja en el sitio.

### Conversaciones (`/calls` del cliente y `/admin/calls`)

- Las conversaciones de llamadas y API (los chats de WhatsApp van en Mensajes), con filtros por agente y período (en
  `/admin/calls`, también cliente), en la URL.
- En `/admin/calls`, una tabla por solapa: **Entrantes**; **Salientes** (del agente y directas); **Pruebas de
  clientes** (del panel y al celular, de cualquier cliente); **Link web**; **Landing** (la demo de la landing, siempre
  del cliente Atentina); **API y otras** (API y loadtest). El cliente ve todas juntas.
- **Datos del análisis** ([`FILTRO_ANALISIS.md`](features/FILTRO_ANALISIS.md)): con un **Agente** elegido aparece el bloque
  "Datos del análisis" (en Conversaciones, Mensajes y Chat web). **Agregar dato** suma una fila (hasta 5, todas deben
  cumplirse): el dato (grupos **Versión vigente** y **Versiones anteriores**), el operador según su tipo (contiene, es,
  desde, hasta, tiene dato, sin dato) y el valor (texto, número >= 0, Sí/No u opción). El texto se aplica al dejar de
  escribir. Las filas viven en la URL (`f=nombre:operador:valor`, repetido) y sobreviven a recargar; cambiar de agente o de
  cliente las borra. Las conversaciones sin análisis solo entran con **sin dato**.
- Se puede filtrar por campaña (también en Reportes): los intentos de una campaña de llamadas y las
  conversaciones que abrió la respuesta de un contacto.
- Tabla paginada, filtrable además por estado y origen. Cada conversación ocupa una fila de una línea, con las
  columnas **Fecha**, **Cliente**, **Atendió**, **Contacto**, **Empresa**, **Número**, **Duración** y **Estado**;
  lo que falta se ve con una raya. **Cliente** y **Empresa** son solo del admin: el cliente no las ve. Una llamada
  en curso suma la marca **En vivo** en la duración; las de WhatsApp no tienen duración. Las llamadas de voz de
  WhatsApp por QR llevan la insignia **WhatsApp (QR)** al lado del número (y en **Origen** del detalle).
- **Estado:** los datos extraídos del análisis, `captured/total datos`, con un punto: verde si están todos,
  amarillo si falta alguno y rojo si no se extrajo ninguno. Sin datos que extraer (llamadas directas sin campos de
  análisis) va una raya. Mientras la extracción final de una llamada de voz está en la cola de la app, dice
  **Analizando…** en lugar de los datos, y el detalle se refresca cada 2 s hasta que aparecen.
- **Volver a correr el análisis:** el ícono de la fila (y el botón del detalle, arriba a la derecha) abre un menú
  con **La última versión del agente** o **La versión de esta conversación (vN)**; la confirmación avisa que pisa
  los datos y el resumen actuales. La primera usa el análisis completo de la última versión (prompt, datos, tipos y
  etapa del LLM); la segunda, el de la versión con la que corrió. Solo aparece si el agente tiene análisis, no es tu
  propio agente, la llamada no está en curso y la extracción final no está corriendo. Lo que la nueva corrida no
  extraiga queda vacío. Solo un Admin del
  cliente o de la plataforma, con tope por hora; si la extracción no llega a tiempo, sigue en el fondo (aviso
  amarillo) y la lista, que se refresca sola, la muestra cuando termina.
- Un click en la fila abre el detalle; las acciones del admin (ver como el cliente, borrar) son íconos fijos a la
  derecha, a la vista aunque la tabla tenga scroll.
- En el detalle, **Fin de llamada** dice quién cortó ("Cortó el destinatario", la persona del otro lado de la
  llamada), del mismo `ended_reason`.
- En todas las tablas de llamadas (Teléfono del equipo, Llamadas del agente, ficha del contacto, contactos de una
  campaña) un click en la fila abre la conversación.
- **Llamada completa** (número con **Grabar la llamada completa**): arriba de la transcripción, un reproductor con el
  audio entero y **Descargar** (Ogg/Opus). Estéreo: a la izquierda quien está en el teléfono, a la derecha lo que
  escuchó (agente, música, equipo).
- **Llamadas del equipo** (planes con llamadas directas): las **directas** las hace una persona desde Teléfono y
  las **entrantes del equipo** las atiende una persona en un número del equipo. Sin agente, la columna
  **Atendió** dice "Llamó: Ana" o "Atendió: Ana"; si atendió alguien sin usuario del panel vinculado, "Atendió:
  el equipo"; si terminó sin que nadie atienda, "Nadie atendió".
  Dos filtros más: **Atendió** (todas, agente o equipo) y **Usuario** (quién llamó o atendió); el admin elige
  antes un cliente.
- **Borrar (solo en `/admin/calls`):** cada fila tiene el ícono de borrar a la derecha y las casillas para
  seleccionar varias estilo Gmail (la del encabezado selecciona la página; la barra muestra cuántas
  hay y las borra juntas). Siempre pide confirmación. Se borra la conversación con sus mensajes,
  grabaciones y su consumo del mes; las que tienen una llamada en curso no se pueden borrar.

### Llamadas del agente (`/outbound`)

- El agente llama a un contacto o a un número.
- **Formulario:** agente, destino (un contacto de la agenda, buscado por nombre o teléfono, o un número
  suelto en formato +549…), número de origen, **Valores de prueba** y **Llamar**. Con un contacto, su nombre y
  email también le llegan al agente (como en una campaña: `{{nombre}}`). Al elegir el agente aparecen sus variables
  declaradas o usadas en el prompt, prellenas con su default, y la fila `motivo`, que el agente lee si su prompt
  dice `{{motivo}}`; viajan como `variables` de la llamada (una fila vacía no se manda). Para probar un agente sin
  llamar, la pestaña Probar.
- Un número en la lista de bajas de voz del cliente (Tus clientes, Bajas) no se llama (409).
- **Últimas llamadas:** las 10 salientes más nuevas, con estado, duración y resultado (el de la
  plataforma: "Fuera de tema" si el agente cerró con ese motivo; en las conversaciones viejas, el que
  definió el agente de entonces). Si nadie atendió o estaba ocupado, la llamada queda igual en la lista (y en Conversaciones) con la marca **No atendida**. Si el agente tiene prendido el resumen por
  email, al cortar le llega al equipo.
- El detalle de la llamada muestra el motivo entre las variables de la conversación, con fuente "pedido de la llamada".
- Acá llama el agente. Para llamar vos, hablando desde el navegador, está **Teléfono del equipo** (abajo).

### Teléfono del equipo (`/telefono`)

Llamadas **sin agente** ([`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md)): hablás vos (o alguien de tu
equipo) desde el navegador, y el contacto ve el número de la empresa. Está en **Canales > Teléfono del equipo** en los
planes con llamadas directas; en el Free la pantalla muestra el aviso de plan con **Mejorar mi plan** y queda
atenuada. Toda llamada del equipo **se graba y se transcribe** (queda en Conversaciones); el aviso "Esta llamada
está siendo grabada." es opcional (**Cuenta > Números**). Entrando como el cliente (soporte) no se puede llamar ni atender.

**Llamar**
1. **Sale desde:** el número que ve el contacto. Aparece solo si tu cuenta tiene más de un número; se recuerda
   en este navegador. Sin ningún número asignado hay un aviso y no se puede llamar.
2. Elegí un contacto de la agenda (buscador por nombre o teléfono) y tocá **Llamar**,
   o escribí un número en **O marcá un número** (formato internacional, `+5493515551234`) y **Llamar**.
   A la derecha, el contacto elegido con su nota, su historial (**Últimas llamadas**, las del agente y las
   directas) y **Ver la ficha**. Abajo, **Mis últimas llamadas** (entrantes y salientes tuyas).
3. El navegador pide el micrófono. Usá auriculares: sin ellos la voz del contacto vuelve como eco.
4. **Contacto que pidió no recibir llamadas** (marca "No quiere llamadas"): se puede llamar igual, con una
   confirmación ("Llamar igual"); en el detalle de la llamada queda quién lo confirmó.
5. **Bloqueado** (Tus clientes, Números bloqueados): el botón queda apagado y el tooltip dice por qué. También se
   apaga si ya estás en una llamada.

**Barra de llamada** (abajo, en todo el panel del cliente; la llamada sigue mientras navegás):
- Estados: Conectando micrófono, Conectando, Llamando, Sonando, En curso (con el tiempo) y, al terminar,
  Terminada (también "no atendió", "ocupado", "falló" o "cortada"), con **Ver la conversación**.
- **Silenciar** / **Activar micrófono**, **Teclado** (para menús tipo "marque 1") y **Transcripción** (las frases
  en vivo, del contacto y tuyas, y las teclas: "Marcó 123"). Si el navegador frena el audio, aparece **Activar el audio**.
- **Cortar** termina la llamada. Al cerrar o recargar la pestaña el navegador avisa; si se recarga igual, la
  barra dice "Tenés una llamada en curso" con **Volver a entrar** (en esa pestaña).
- Al terminar una llamada a un número que no está en la agenda, **Guardar como contacto**.
- Sin llamada, la barra muestra el link a Teléfono del equipo y el switch **Disponible**.

**Recibir llamadas en el panel**
- **Disponible** (switch en el encabezado de Teléfono del equipo y en la barra): mientras está prendido y el panel abierto,
  te suenan las entrantes de los números atendidos por el equipo donde estés en la lista de personas (ver [Números
  de teléfono](#4-números-de-teléfono-números), **Quién atiende**). Hace falta que tu usuario esté asociado a una
  persona de Tu equipo.
- Una entrante muestra "Llamada entrante", el número o contacto, la línea a la que llaman y un timbre. **Atender**
  te pasa a la llamada; **Rechazar** la saca solo de tu pantalla. Si la atiende otra persona primero, el aviso
  es "La atendió otra persona".
- Si el número suena primero en el teléfono, la persona atiende ahí ("marcá 1 para atender") y no hace falta el panel.
- En el celular se puede usar el panel como teléfono con la pestaña abierta y la pantalla encendida: con la
  pantalla bloqueada el navegador puede cortar el micrófono. Para recibir llamadas con el celular apagado o la
  app cerrada, cargá el celular de la persona en Tu equipo.

**Llamada creada desde la API o el MCP** (por ejemplo, tu agente de IA que pide "llamá a Juan"): la API devuelve un
link `/telefono/llamada/<id>`. Al abrirlo con tu usuario aparece **Entrar a la llamada** (A, Desde): el click da el
permiso del micrófono y la llamada sigue en la barra. Si la abre otro usuario, "La llamada es de otro usuario";
si ya terminó, "La llamada terminó" con el link al detalle. Sin entrar en 2 minutos, la llamada falla
(`user_not_joined`).

### Detalle de una llamada (`/calls/<id>`)

- **Resumen:** arriba de todo, el resumen del análisis si el agente lo tiene prendido.
- **Cabecera:** contacto, empresa, origen, número del cliente, fecha, estado, duración, motivo de fin,
  datos obtenidos, resultado, y agente con versión. En una llamada del equipo (sin agente) no hay datos ni
  resultado: en lugar del agente dice **Llamó** o **Atendió** con la persona, la conversación ocupa todo el ancho
  y, si se llamó a un contacto que había pedido no recibir llamadas, un aviso amarillo dice quién lo confirmó.
  Cada frase trae su audio (la grabación es siempre) y el chat rotula "Contacto" o "Quien llamó".
- **Variables:** nombre, valor (las ocultas, `•••`) y fuente en palabras: "del sistema", "valor por defecto",
  "contacto o campaña", "pedido de la llamada", "pre-call (slug)" o "herramienta (slug)". La tabla no se muestra si
  la conversación solo tiene variables del sistema (las viejas no tienen de usuario, aunque la API sume las suyas).
- **Estado:** cada dato del análisis, en su orden, con su valor (o `–`) y "Obtenido" en los capturados; los valores
  rechazados se muestran en rojo. Los recién obtenidos se resaltan unos segundos.
- **Lo que recibe el modelo:** plegable, con el prompt renderizado del primer turno (las variables ya sustituidas), las
  herramientas del último turno y el protocolo del canal (llamada o WhatsApp). Sin registro de herramientas
  (conversaciones viejas) lo avisa; sin prompt guardado no aparece.
- **Conversación:** el chat. Con **Salida del LLM** se despliega lo que devolvió el LLM en cada turno
  (conversación y extracción, con su tiempo y razonamiento); si el agente tiene **Grabar audio**
  prendido, cada mensaje trae el reproductor de su WAV. Bajo la respuesta del agente van las imágenes y videos que
  devolvió una herramienta (con su descripción); si no están disponibles dice **Imagen no disponible** o **Video no
  disponible** (con el estado si se rechazó o falló el envío). En una llamada derivada, el tramo con la persona del
  equipo empieza con el separador "Llamada con <persona>", y lo que dijo ella va del lado del agente, en una
  burbuja blanca con borde y su nombre ("Ana Pérez (equipo)").
- **Crear caso de eval:** cada respuesta del agente que tiene un mensaje del usuario justo antes ofrece
  **Crear caso de eval**. Abre la conversación hasta ese turno, lo que respondió el agente y el resultado de la
  herramienta; los chequeos sugeridos vienen tildados, se puede seleccionar texto de la respuesta para sumar
  **No tiene que decir esto**, **Probar ahora (5×)** la corre sin guardar y **Guardar** la deja en la pestaña
  Evals del agente ([`features/CASOS_DE_PRUEBA.md`](features/CASOS_DE_PRUEBA.md)). No aparece en la apertura ni
  en lo que dijo una persona del equipo.
- **Teclas marcadas:** en llamadas del agente, del equipo y en derivaciones, las teclas que marca quien llama (y, en una saliente
  directa, las del teclado del panel) van en su lugar como un renglón chico centrado: "Quien llamó marcó 123",
  "Ana Pérez marcó 2". Dígitos seguidos (menos de 3 s entre uno y otro) quedan en el mismo renglón.
- **Latencia por turno:** E2E, EOU, STT, endpointing, LLM, TTS y audio, con promedios y máximos.
- En el panel del cliente (también entrando como él), las dos cosas son **Detalle técnico**: el interruptor del
  chat y, al final, una tarjeta plegada con la latencia. En `/admin/calls/<id>` se ven a la vista, con el cliente
  en la cabecera, y **Abrir como el cliente** abre la conversación en su panel.
- Mientras la llamada sigue, todo se actualiza cada segundo.
- **Cortar llamada** (arriba a la derecha, mientras está en curso): cuelga en el momento; termina con
  `hangup_by_user`.
- **Volver a correr el análisis** (arriba a la derecha, terminada y con análisis, solo Admin del cliente):
  el mismo menú de la lista (la última versión del agente o la de la conversación); al terminar, el detalle se
  actualiza solo y muestra los campos de la versión que lo corrió.
- **Analizando…** (en la tarjeta **Estado**, mientras la extracción final está en la cola): los datos todavía no
  están y el detalle se refresca cada 2 s; el botón de re-análisis no se muestra. Con **No se pudo analizar**
  (insignia roja) se puede volver a correr a mano.
- **Bloquear número** (en las entrantes): las próximas llamadas de ese número a los números del cliente se
  cortan sin atender. Se desbloquea en Tus clientes, **Números bloqueados**.
- **WhatsApp:** en lugar de estado, duración y fin de llamada muestra el último mensaje del contacto y
  los envíos fallidos, con el último error de Meta (131047: pasaron más de 24 h desde el último
  mensaje del contacto, no se puede mandar texto libre). No hay latencia por turno. Mientras la
  conversación está activa se actualiza cada 3 s.
  - **Cerrar conversación** (arriba a la derecha): el próximo mensaje de ese contacto empieza una
    conversación nueva, con la versión vigente del agente. Sirve después de cambiar el agente: un chat
    sigue con la versión con que empezó hasta 24 h sin mensajes. La cerrada queda en el historial,
    con la píldora "Cerrada".
- **Notas de voz:** en el chat, el mensaje del contacto que llegó como audio lleva el rótulo
  "Transcripción de nota de voz" (se ve el texto que entendió el STT, no el audio), y la respuesta que
  salió como audio, "Enviada como nota de voz". Si la nota de voz falló y salió en texto, no lleva rótulo.
  Si en el mismo turno el contacto escribió y mandó un audio, el mensaje no lleva rótulo y la parte
  transcripta empieza con `[nota de voz transcripta]`.

Motivos de fin frecuentes (`ended_reason`):

| Motivo | Qué pasó |
|---|---|
| `completed` | El agente terminó el workflow y cortó. |
| `off_topic` | El agente cortó porque la llamada no tenía que ver con su objetivo (broma, burla, acoso, número equivocado). Resultado "Fuera de tema". |
| `hangup_by_user` | La cortó alguien desde el panel (**Cortar llamada**) o la API. |
| `blocked_number` | Rechazada sin atender: el número que llama está bloqueado. |
| `team_loop` | Rechazada sin atender: a un número que atiende el equipo llamó otro número del mismo cliente (un teléfono del equipo desviado de vuelta a la línea). |
| `customer_hangup` | Cortó el destinatario. |
| `quota_exhausted` | Se acabaron los minutos del mes durante la llamada. |
| `concurrency_limit` | Rechazada: el cliente estaba al tope de llamadas simultáneas. |
| `calls_per_hour`, `calls_per_day`, `calls_per_month` | Rechazada: el cliente llegó al tope de llamadas de la hora, el día o el mes. |
| `inbound_minutes`, `outbound_minutes` | Rechazada: sin minutos del mes. |
| `client_inactive` | Rechazada: el cliente está desactivado. |
| `no_answer`, `busy` | La saliente sonó y nadie atendió, o estaba ocupado: la llamada queda como **No atendida**. |
| `sip_call_failed` | La saliente no se pudo marcar (número, troncal o Anura). |
| `dispatch_failed` | La app no pudo despachar el agente a LiveKit. |
| `test_mode_timeout` | Nadie entró a la llamada de prueba en 5 minutos. |
| `person_hangup` | Cortó la persona del equipo (llamada directa o entrante del equipo). |
| `user_not_joined` | Una directa creada por API o MCP: el usuario no entró a la llamada a tiempo. |
| `after_hours`, `team_no_answer` | Entrante de un número del equipo: fuera de horario, o nadie atendió (pasó al respaldo del número). |

### Agentes (cliente)

El usuario de un cliente (o el admin que entró como él) crea y edita sus propios agentes; no ve ni puede tocar los de
otro cliente.

1. **Agentes > Nuevo agente** (o **Crear otro agente** en Inicio): nombre, descripción (opcional) y punto de
   partida (asistente básico, una plantilla por rubro o en blanco). Te lleva a la pestaña **Prompt**.
2. **Prompt**, **Análisis**, **Herramientas**, **Voz y canales** y **Modelo:** las cinco editan la misma
   definición (agente, prompt, primer mensaje y variables; análisis con resumen y datos;
   herramientas, secretos, conocimiento y derivación; voz y grabación; modelo). Se valida mientras editás y
   **Guardar** crea una versión nueva con lo de todas.
3. **Versiones:** historial con autor; **Restaurar** guarda una anterior como versión nueva.
4. **Probar:** **Hablar** (llamada de prueba) o conversación por texto, con un número de quien llama simulado y
   valores de prueba si hace falta, antes de ponerlo a atender. También con **Probar** en la lista. Desde una
   respuesta del chat, **Crear caso de eval**.
5. **Evals:** los casos guardados y su **pasa X/N**; **Correr todos 5×** o **10×**; el detalle con la conversación,
   los chequeos editables, el resultado grabado de la herramienta, el historial, las respuestas, **Correr este
   caso**, **Falla conocida** y **Borrar**. Los casos se crean desde una llamada o desde Probar (no hay «nuevo caso»).
   La pestaña abre en **Corridas** (fecha, estado, casos y, por variante, el modelo y el pasa X/N); un clic en la fila
   abre el detalle: progreso, **Cancelar**, y un plegable por caso con sus chequeos y respuestas. **Casos** lista los
   casos; un clic en la fila abre su detalle. Si ya hay una corrida en curso, un aviso dice que está primera en la lista.
   En la barra de edición, **Correr evals** compara los cambios sin guardar con la publicada: la tabla dice
   publicada X/N y cambios Y/N, en rojo lo que empeora; **Ver comparación** la reabre después de cerrarla. Al guardar,
   si no se corrieron los evals o si algún caso empeora, avisa y deja guardar igual.
   Cada repetición dice qué modelo la contestó y, si fue el respaldo local, por qué (`BadRequestError 400`,
   `circuito abierto`…); la variante muestra **N de M las contestó el respaldo local** y la lista suma **· N respaldo**.
   En el detalle, si hubo respaldos, un aviso naranja lo dice.
   **Probar con otros modelos** abre un modal con hasta 3 filas (una conexión con su modelo, o el LLM de Atentina;
   avisa de la conexión con la última prueba fallida y del modelo inexistente; repeticiones 1×, 3×, 5× (por defecto)
   o 10×; **Publicada sin respaldo**; estimado de turnos). En el detalle de la corrida, cada caso muestra el pasa X/N de cada variante y «empeora» en rojo contra la publicada.
6. Arriba, **Editar** (nombre y descripción), **Archivar/Desarchivar** y **Borrar** (solo si nunca
   tuvo conversaciones ni atiende o atendió un número de WhatsApp, aunque esté archivado).
7. Para que atienda: elegilo en **Números** o en **WhatsApp**.

La pestaña **Prompt**, el slug y **Ver prompt** los ve todo cliente, como el admin. Por API el cliente hace lo
mismo con su API key (`POST /api/v1/agents` sin `client_id`); `engine` ya no existe en la definición
(el de una definición vieja se ignora) y tu propio agente es `external`.

### Si la persona no responde (pestaña Voz y canales)

En las llamadas: qué hace el agente cuando quien llamó queda en silencio
([`ATENCION_TURNO.md`](features/ATENCION_TURNO.md)). **Activar** está apagado en los agentes existentes
hasta que se prende en una versión nueva (uno creado de una plantilla ya lo trae prendido); por
WhatsApp no aplica.

- **Activar** prende los avisos: con los valores por defecto, a los 7 s de silencio el agente repite la
  última pregunta, a los 14 s avisa de nuevo y a los 30 s cierra la llamada con un aviso.
- **Repetir la última pregunta a los / Espera entre avisos / Cantidad de avisos** ajustan esos tiempos
  (en segundos; 0 avisos = solo el cierre).
- **Cerrar la llamada a los** es el silencio total desde la última respuesta del agente. Al vencer, hace
  lo que dice **Al cerrar**: **Cortar** o **Pasar con una persona** (un área marcada en Derivación a
  personas; vacío = la primera).
- **Texto del primer aviso / Texto del cierre** cambian qué dice en cada caso; vacíos = los de la
  plataforma. **Repetir cuando pide ¿cómo? o dice que no escuchó** repite su última respuesta tal cual, y
  Con eso prendido, **Cuándo repetir** (texto sugerido editable, tope 300) dice al
  modelo en qué casos llamar a esa herramienta. **Pedir que repita si no se entiende lo que dijo** entra en juego si la persona habló pero no se pudo
  transcribir.

Guardar sin tocar la sección no cambia la versión: el bloque `turn_attention` solo va a la definición si
está prendido o si algún valor difiere del default.

### Modelos (cliente) y Modelo de lenguaje de un agente

Por defecto todos los agentes contestan con el modelo de Atentina, **atentina-conversational-v1** (el
servidor propio: la conversación no sale). Con **BYOK** el cliente trae la clave de su proveedor y elige,
por agente, desde qué turno lo usa ([`LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md)).

1. **Modelos > Nueva conexión** (el admin, en la ficha del cliente, pestaña **Modelos**, o entrando como él): proveedor
   (Anthropic, OpenRouter u OpenAI compatible, con su URL base), nombre, API key y modelo por defecto.
   Al guardar se **prueba** sola: dice si la clave y el modelo andan, cuánto tardó y cómo pide el JSON
   ese proveedor. La clave se guarda cifrada y no se vuelve a mostrar (solo `…1234`).
2. En la lista: **Probar** de nuevo, **Editar** (nombre, modelo, o rotar la clave) y **Dar de baja**.
   La columna *Agentes* dice cuántos la usan: al darla de baja pasan a atentina-conversational-v1.
3. **Agente > Modelo > Modelo de lenguaje:** arriba se elige entre **Modelo atentina-conversational-v1**
   (el default) y **Un modelo por etapa**. La segunda opción se habilita cuando hay más de un modelo de
   Atentina o el cliente ya cargó una conexión; sin ninguno de los dos, la sección lo explica con el botón
   **Cargar una clave**. Volver al modelo de Atentina pide confirmación y quita las etapas.
4. **Configurar parámetros del modelo** despliega todos los parámetros del modelo (temperatura, `top_p`,
   `top_k`/`min_p`, razonamiento y su tope, máximo de tokens…) con su **valor por defecto**, el recomendado
   para el modelo. Para cambiarlos: **Cambiar valores** y confirmar (se pregunta una vez por
   edición). Solo los cambiados van a la definición, marcados como *Cambiado*, y se vuelven al default
   con la flecha o con **Volver todo al default**. Sin default conocido (otro proveedor) dice *Automático*.
5. **Por etapas:** una etapa por tramo de la conversación. *Desde el turno* es el mensaje número N de la
   persona (la apertura no cuenta); la primera empieza siempre en 1 y hay hasta 3. Cada etapa elige quién
   contesta: un modelo de Atentina (el default primero) o una conexión. Con un modelo de Atentina no hay
   campo de modelo; con una conexión, su modelo (la lista sale del proveedor; si no la da, se escribe) y,
   en **Parámetros de esta etapa**, los parámetros del modelo o del proveedor elegido.
6. **Usar atentina-conversational-v1 si el proveedor falla** (activado por defecto): si el proveedor da
   error, ese turno lo contesta el servidor propio. Apagado, el error corta el turno.
7. Las conversaciones con una etapa externa **salen de Atentina**: el editor lo avisa. En el detalle
   de una conversación, cada llamada al modelo muestra proveedor y modelo, y cuándo contestó el respaldo.
8. **Análisis al terminar > Modelo de la extracción:** *El de la conversación* (el del turno que la lanza)
   o un modelo de Atentina o una conexión aparte, con **Parámetros de la extracción**. Con otro modelo, la
   extracción usa sus defaults y no la generación del agente, pensada para conversar. La traza del turno y
   la de la extracción muestran cada modelo.

Con la definición validada, si el modelo de una etapa OpenRouter no existe, no tiene proveedores o
termina en `:free`, o si una conexión tiene la última prueba fallida, el editor muestra **Avisos del
modelo de lenguaje** (amarillo, con el campo al que lleva cada uno) y al guardar pregunta **Guardar
igual / Revisar**; nunca impide guardar. Para conexiones `openai_compatible` y `anthropic` solo se avisa
de la conexión: no hay catálogo público que consultar sin pegarle a su endpoint en cada tecla
([`LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md)).

### Modelos de inferencia (admin, `/admin/llm`)

El catálogo de la plataforma: los servidores de inferencia y sus modelos, que el cliente elige por slug en un agente
([`LLM_CONEXIONES.md`](features/LLM_CONEXIONES.md), "Modelos de Atentina"). Solo admin: un cliente y un admin en
"ver como cliente" no entran (redirige y la API da 403). Las claves se guardan cifradas y solo se ven `…last4`. La
lista se filtra con **Conversación | Embeddings** y muestra un solo **Predeterminado** por tipo.

- **Servidores de inferencia > Nuevo servidor:** tipo (OpenAI compatible u OpenRouter), nombre, URL base (solo
  compatible: un host interno o una URL https pública) y API key (opcional en compatible —sin ella usa la clave
  interna—; obligatoria en OpenRouter), afinidad y reintentos. **Restringido** marca los OpenRouter o públicos: sus
  modelos solo los usan los clientes habilitados. **Editar** cambia el nombre, la URL, rota la key (dejala vacía
  para conservar la actual), la afinidad y si está habilitado. **Probar** lee la API del servidor y muestra los
  modelos que sirve (no guarda nada). En un restringido, **Clientes** abre **Clientes habilitados**.
- **Modelos > Nuevo modelo:** slug inmutable (lo guarda la definición del agente), nombre, **Tipo** (Conversación o
  Embeddings; no se cambia después), servidor y el id del modelo (de la lista que sirve el servidor o escrito). En
  Conversación, además: cómo acepta el razonamiento (plantilla, esfuerzo o ninguno), los parámetros aceptados, sus
  valores por defecto (y los de cuando el razonamiento está prendido, si es por plantilla) y los proveedores de
  OpenRouter (solo en un servidor OpenRouter). En Embeddings se ocultan parámetros, defaults, razonamiento y
  proveedores, y aparece **Prefijo de la consulta** (hasta 500, multilínea: se antepone solo a la consulta, no a
  las entradas, y cambiarlo no recalcula). Al final, si es el predeterminado y está habilitado. **Editar** cambia
  todo menos el slug y el tipo. **Probar** en conversación corre la salida JSON guiada de las BYOK (`json_schema ·
  N ms`); en embeddings embebe dos textos (`N dimensiones · M ms`).
- **Un solo predeterminado por tipo.** El de conversación, en un servidor OpenAI compatible no restringido,
  contesta cuando el agente no elige modelo y es el respaldo de todos; el de embeddings puede estar en un servidor
  restringido (OpenRouter) y lo usa la búsqueda de la base de conocimiento de todos los clientes. Ninguno se desmarca
  ni se deshabilita sin marcar otro del mismo tipo, y el de conversación no se puede mover a un servidor restringido.
  *Agentes* cuenta los que usan ese slug en una etapa o en `analysis.llm`: el cambio les rige en el turno siguiente
  al refresco del catálogo (hasta 30 s).
- **Recálculo de embeddings:** antes de marcar otro default de embeddings o de cambiar el modelo o el servidor del
  default, pide `reindex-preview` y confirma: «Se recalculan N entradas y M huecos de todos los clientes (~T tokens,
  ~US$ X)». Mientras tanto, la búsqueda por significado solo ve lo recalculado; la búsqueda por palabras ve todo.
  Sin precio disponible, el aviso muestra solo entradas, huecos y tokens. En el default de embeddings la lista
  muestra **Recalculando 3.400 de 12.000** (refresca cada 5 s mientras falte) o **Al día**.
- **Clientes habilitados:** el buscador elige un cliente, con **Key propia** opcional (sin ella usa la global del
  servidor). **Rotar key** la reemplaza (otra vez `…last4`), **Quitar** le saca el servidor: sus agentes con esos
  modelos pasan al predeterminado. El límite de gasto se pone en la key, en OpenRouter: la plataforma no mide ni
  corta el gasto, y el cliente no ve ni sabe de su key.

### Herramientas (`/tools`)

Lo que el agente puede hacer durante una conversación ([`HERRAMIENTAS.md`](features/HERRAMIENTAS.md)): consultar un turno,
crear una reserva, buscar una deuda. Está si el plan incluye
herramientas (`max_tools`); las de código, si incluye `code_tools`.

- **Nueva herramienta > Llamar a una API:** método y URL (con `{variables}` de la ruta) y pestañas
  **Ruta**, **Query**, **Headers**, **Body**, **Autenticación**, **Respuesta** y **Mientras se espera**. Cada parámetro
  lo completa **el agente** (con una descripción: qué dato es) o es un **valor fijo** (puede llevar variables:
  al tipear `{{` aparece la lista con las del sistema, los secretos del cliente por nombre y las que declaran los
  agentes que usan la herramienta o asignan otras; el host de la URL no las admite). El agente solo ve los que
  completa. **Autenticación:** elegir una **Credencial** del
  cliente o crearla ahí (**Nueva credencial**: Bearer, API key en header o query, Basic u OAuth2 client
  credentials, con su valor); "Configurada en esta herramienta" es la opción avanzada. **Lo que ve el
  agente** muestra la función tal como le llega al modelo; si la herramienta trae imágenes y videos, la nota de
  medios se muestra aparte, rotulada **Solo WhatsApp y chat web** (en voz la descripción va sin ella). **Secretos
  que pide** marca **Cargado** o **Falta** (con **Cargar valor**).
- **Imágenes y videos** (en **Respuesta**, también en las herramientas de código): el interruptor **El resultado
  trae imágenes o videos** agrega el bloque `media` ([`HERRAMIENTAS.md`](features/HERRAMIENTAS.md)): **Lista**
  (ruta en el resultado, ej. `fotos`), **URL de cada uno**, **Tipo** y **Descripción** opcionales (rutas relativas
  a cada item) y **Cantidad máxima** (1 a 5). Esos medios se descargan y validan al turno en WhatsApp y chat web;
  la descripción que ve el modelo suma la nota de medios solo en esos canales (en voz va sin la nota; el editor la
  muestra aparte con el rótulo **Solo WhatsApp y chat web**). Guardar desde el formulario conserva el bloque tal cual.
- **Nueva herramienta > Escribir código:** una función en JavaScript (`export default async function
  ({ args, secrets, call, vars })`) que arranca con un ejemplo. Al lado: **Parámetros**, **Secretos que
  usa** (llegan en `secrets`), **Hosts permitidos** (la función solo puede llamar a esos dominios) y el
  tiempo máximo.
- **Probar** (los dos tipos): los argumentos como los mandaría el agente; usa los secretos del cliente,
  los valores propios de un agente si se elige uno, o valores solo para la prueba (no se guardan), los valores
  de las variables que nombra la definición (`{{x}}`, cada una con su campo) y el resultado: el pedido enviado (con los secretos
  tachados), la respuesta, **Imágenes y videos** si el resultado los trae (tipo, descripción, host, tamaño y estado o
  motivo si falló; sin URL, porque se descargan y validan sin guardar), lo que recibe el agente y los logs del código.
  Llama de verdad a la API.
- Para que un agente la use: en el agente, **Herramientas** (la pestaña del agente), elegirla; si le falta
  un secreto, la herramienta dice **Falta X** y se carga ahí (**Cargar valor**: para todos los agentes o
  solo este). Sin sus secretos el agente no se guarda. Cambiar una herramienta rige en todos los agentes
  que la usan; no se puede borrar mientras un agente la use. Al guardar una revisión nueva de una herramienta
  usada, un aviso enlaza a los evals de cada agente que la usa.

### Conocimiento (`/knowledge`)

Lo que los agentes saben de la empresa ([`CONOCIMIENTO.md`](features/CONOCIMIENTO.md)): bases con preguntas y
respuestas, y las preguntas que el agente no supo contestar. El menú lo muestra en **Agentes**, con el contador
de pendientes al lado si hay alguno; sin la función en el plan lleva el candado y la pantalla muestra el aviso de
plan. En soporte se edita igual.

- **Entradas:** elegí la **Base** arriba (el Admin también puede **Nueva base**, con nombre, identificador que se
  autogenera desde el nombre y se puede editar —sin tildes, minúsculas, números y `_`, con sufijo si ya existe—, y
  descripción, y **Borrar base** con confirmación; no se borra una base que usa un agente vigente). Un Usuario ve
  las bases y edita sus entradas, pero no crea ni borra bases. La tabla lista las entradas con **Pregunta**,
  **Respuesta**, **Estado** (el switch **Activa** / **Inactiva** la prende o apaga), **Origen** (Manual, Hueco o
  Importada) y las acciones **Editar** y **Borrar** (con confirmación). El buscador filtra por pregunta, respuesta
  o medios. **Nueva entrada** y **Editar** abren un modal con **Pregunta**, **Respuesta** y **Fotos y videos**
  (hasta 5: arrastrar o elegir archivos, miniatura, **Descripción** obligatoria, subir/bajar y quitar; los
  guardados se ven con el archivo del panel, la descripción se guarda por fila y se borran con confirmación; en
  una entrada nueva se suben al crearla; los errores de la API se muestran en el modal). **Importar CSV** acepta
  el texto o un archivo (`base,pregunta,respuesta` o `pregunta,respuesta`, encabezado opcional) y muestra cuántas
  entradas se crearon y, si las hubo, las filas que no entraron con su motivo. **Probar búsqueda** corre la misma
  búsqueda que el agente y lista los resultados con **Puntaje** (fusión), **Semántica** y **Léxica**, y las
  miniaturas de sus fotos y videos; si no se pudo buscar, avisa **No se pudo buscar: <motivo>**.
- **Pendientes:** las preguntas sin respuesta con más ocurrencias primero, cuántas veces aparecieron, la última
  vez, la base sugerida, el **Borrador del equipo** (lo que contestó una persona en una conversación), la **Entrada
  parecida** (enlaza a su base) y los enlaces a las conversaciones de origen. Acciones (solo en pendientes):
  **Responder y agregar** (modal con **Base**, **Pregunta**, **Respuesta** y **Fotos y videos** opcionales con
  descripción obligatoria: crea la entrada y sube cada archivo; si falla una subida avisa y deja **Subir medios**
  para reintentar), **Fusionar con entrada** (elegí una entrada del cliente y, si querés, una **Respuesta
  (opcional)** que reemplaza la actual) y **Descartar** (con confirmación; una pregunta parecida no vuelve a
  aparecer). Un pendiente que volvió muestra la insignia **Volvió**, **Respondida el <fecha> con «<título>»
  (<base>)** y el motivo probable (la entrada está desactivada, la base no está en el agente, la búsqueda no la
  encontró: revisá la conversación, o la entrada ya no existe); **Fusionar con entrada** viene con esa entrada
  elegida.

### Secretos

**Agentes > Secretos**: lo que usan las herramientas para entrar a los sistemas del cliente.

- **Credenciales:** la autenticación de cada API (nombre, tipo y sus datos, y el valor, que se guarda en un
  secreto). Se crean acá o desde la herramienta; **Editar** cambia todas las herramientas que la usan. No se
  borra mientras una herramienta la use.
- **Secretos:** tokens y claves para todos los agentes, `{{secrets.NOMBRE}}` en una herramienta. Se
  escriben una vez y no se vuelven a mostrar (`••••` y los últimos 4); **Reemplazar valor** los rota en
  todos los agentes. **Falta** marca los que piden las herramientas y no están. **Agentes con otro valor:**
  los que tienen uno propio (se carga en el agente, **Usar otro valor acá**; **Pasar al cliente** lo sube
  para todos).

### Voces

Catálogo de las 41 voces del TTS, con género, WER y velocidad (car/s), filtrable, y la prueba de voz (hasta 250
caracteres; queda en Uso de la API y no descuenta minutos).
La voz por defecto de un agente es `agent.voice` en su definición.

### Texto a voz (`/texto-a-voz`) y Transcribir (`/transcribir`)

En todos los planes. **Texto a voz:** pegá el texto o subí un `.txt`, elegí la voz y tocá Sintetizar. **Transcribir:** elegí
un audio y tocá Transcribir. Se procesa en segundo plano, se puede salir de la pantalla y todo queda guardado abajo: escuchar,
ver el texto, copiarlo, bajarlo como `.txt`, bajar el audio en MP3, WAV, OGG o FLAC, y borrar. Texto a voz descuenta de
los minutos de síntesis del plan y Transcribir de los de transcripción (los de la API), por segundos reales de audio; si
falla, no descuenta. Borrar no devuelve minutos. Debajo del botón dice cuántos minutos quedan del cupo de esa pantalla; si el plan
no lo incluye (cupo en 0) lo dice y el botón queda deshabilitado, y sin cupo se muestra el mensaje del servidor. Un admin que entró como
el cliente solo ve el historial. Detalle: [`features/ESTUDIO.md`](features/ESTUDIO.md).

### WhatsApp (cliente)

Conectá tu número de WhatsApp Business para que lo atienda uno de tus agentes, por texto y notas de voz. Se conecta
con el registro de Facebook («Conectar WhatsApp», Embedded Signup) o con **tu propia app de Meta**
([`WHATSAPP.md`](features/WHATSAPP.md)); el registro de Facebook se oculta con `WA_EMBEDDED_SIGNUP=false`.
Con `WA_QR_ENABLED=true` y un plan con **Números por QR** aparece **Conectar por QR (no oficial)**. Si el plan no
lo incluye no se muestra nada de QR (ni botón ni aviso): si una cuenta QR pierde el cupo, el motivo se ve en su
estado. El modal pide agente, nombre opcional y la casilla del aviso de riesgo (desmarcada, con link a la versión
exacta del texto): sin la casilla el alta está deshabilitada. En soporte el alta está oculta y se explica el
motivo; ver el QR, renovarlo o pedir código sí. Los motivos de estado de una cuenta QR y los errores 429/409 se
muestran traducidos; en `connection_lost` la cuenta se reconecta sola y **Volver a vincular** pide confirmación
antes de borrar la vinculación. Con `WA_QR_CALLS_ENABLED=true`, el Admin del cliente ve en el menú de la cuenta QR
**Llamadas**: el interruptor **Atender llamadas** (apagado por defecto) hace que el agente atienda las llamadas de voz
de WhatsApp al número. Las que no atiende siguen sonando en el celular, y las atendidas gastan minutos entrantes.
Ver [`WHATSAPP_QR.md`](features/WHATSAPP_QR.md).

1. **Conectar WhatsApp** (Embedded Signup, hacia el final de esta sección): en la ventana de Meta podés conectar
   un número nuevo o el que ya usás en la app de WhatsApp Business; ese sigue en el teléfono (coexistencia). Elegí
   **Quién responde**: **Agente** (contesta la IA) o **Dueño** (lo atendés vos y la IA no contesta). Si el número
   también es personal, conviene Dueño o un segundo número para el agente.
2. **Conectar con mi app de Meta:** la ventana trae la guía (crear en tu Business Manager una app tipo Business con
   WhatsApp, pasarla a Live y crear un usuario de sistema con token permanente con `whatsapp_business_messaging`
   y `whatsapp_business_management`) y el formulario: Phone number ID, WABA ID, token, app secret y agente. Al
   guardar, la plataforma valida el número contra tu WABA y suscribe tu app.
3. **Datos del webhook:** el panel te da la **URL del webhook de tu número** y su **verify token** (menú de la fila >
   **Datos del webhook**). Pegalos en tu app de Meta (Webhooks > WhatsApp Business Account) y suscribí `messages`.
4. **Medio de pago:** Meta cobra los mensajes a tu cuenta, no a nosotros. Cargalo en
   [WhatsApp Manager](https://business.facebook.com/wa/manage/home/).
5. **Estado** de cada número (con el badge **App propia** o **Coexistencia**):
   - **Conectado:** responde.
   - **Pendiente:** falló la suscripción o el registro en Meta. Menú > **Reintentar suscripción** o **Reintentar
     registro** (con el PIN si Meta dice que es incorrecto).
   - **Desconectado:** Meta rechazó el acceso (lo quitaste o venció). Menú > **Actualizar token**.
   - **Calidad** (Alta, Media, Baja) y límite de envío, según Meta. **Releer datos de Meta** los actualiza.
   - Un número que sigue en la app (**coexistencia**) muestra "el número sigue en tu app": abrí la app en el
     teléfono al menos cada 14 días; si no, Meta lo desconecta y el motivo aparece traducido.
   - En un número con coexistencia, el switch **Mostrar en Mensajes lo que escribís desde la app de WhatsApp
     Business** (en el alta y en Editar; apagado por defecto) muestra en Mensajes esos mensajes como "Escrito
     desde la app"; apagado, no aparecen.
6. **Quién responde y agente:** se cambian en la fila; el agente vale para las conversaciones nuevas.
7. **Ruteo por contacto:** en el menú de la fila (solo en modo Agente), elegí los agentes y cargá los contactos que
   atiende cada uno (mensajes y llamadas de WhatsApp); los demás los atiende el agente por defecto.
8. **Plantillas:** abajo, por número. Lista las de tu cuenta con su estado (En revisión, Aprobada,
   Rechazada con el motivo) y **Nueva plantilla** crea una (nombre en minúsculas y `_`, categoría
   Utilidad o Marketing, cuerpo con `{{1}}`, `{{2}}`… y un ejemplo por variable; botón de enlace y, opcional, un botón de
   respuesta rápida con el texto que quieras, por ejemplo «Aceptar»: es el que usa la rotación del equipo). Meta la revisa.
   Cada plantilla se **edita** y se **borra** desde su fila (el lápiz y la papelera; si alguno no se puede, el tooltip
   dice por qué). Al editar, Meta vuelve a revisar el cambio: si lo rechaza, la plantilla queda Rechazada y la versión
   anterior **no** vuelve; las aprobadas se editan 1 vez cada 24 h (las rechazadas, sin tope); el nombre y el idioma no
   cambian y, en una aprobada, tampoco la categoría. Si cambiás la cantidad de variables, te avisa que campañas y
   áreas mandan los parámetros por posición. Al borrar pide confirmación — crear otra con el nombre de una aprobada
   borrada queda bloqueado 30 días — y si la usa una campaña o un área te lo dice al confirmar: **Borrar igual** la
   borra, pero esos envíos fallan en el momento.
9. **Desactivar** deja de responder ese número; **Activar** lo vuelve a habilitar; **Archivar** lo quita de la lista sin
   borrar el historial (no se deshace; ver el punto 6 de WhatsApp).
10. Con **Embedded Signup** prendido aparece también **Conectar WhatsApp** (ventana de Meta; solo desde
    `https://app.atentina.com.ar`).
11. Un número de **alta manual** (nuestra WABA, que carga el admin entrando como el cliente) no muestra registro,
    datos de Meta ni plantillas al cliente: los maneja el admin.

### Tus clientes (`/contacts`)

Los clientes del negocio (contactos): de ahí salen los destinatarios de las campañas. Lo único obligatorio es el teléfono
(único por cliente, se normaliza a formato internacional); nombre, email y una nota (texto libre, como la de un contacto del teléfono)
son opcionales.

1. **Nuevo contacto** o **Importar CSV**: encabezado `telefono` (obligatorio), `nombre`, `email`
   y `notas`; las demás columnas se ignoran. La vista previa muestra las columnas; el resultado, los
   creados, actualizados, archivados e inválidos (con fila y motivo). Un contacto que ya existe se actualiza:
   lo que no viene no se pisa; la nota solo cambia si viene con texto.
2. **No se borran, se archivan.** El filtro Activos / Archivados / Todos muestra el resto. Se archiva uno
   o varios seleccionados. Un archivado no entra en campañas nuevas y se saltea en las
   que tenía pendientes. Recargar su teléfono no lo desarchiva: **Desarchivar** es explícito.
3. **Ficha** (clic en la fila): datos, nota y campañas en que participó o participa.
4. **Tope:** el tier limita los contactos activos.
5. **Llamar:** el ícono de teléfono de cada fila y el botón **Llamar** de la ficha hacen una llamada directa
   (hablás vos, desde el navegador; ver [Teléfono del equipo](#teléfono-del-equipo-telefono)), saliendo del número que elegiste
   en Teléfono del equipo. Apagado, con el motivo en el tooltip, si el plan no la incluye, el número está bloqueado,
   ya estás en una llamada o no tenés número asignado. Que llame un **agente** es otra cosa: **Canales >
   Llamadas** o una campaña.
6. **Números bloqueados** (al final): sus llamadas entrantes, por la línea o por WhatsApp, se cortan sin
   atender y quedan como rechazadas (`blocked_number`). Se cargan acá (teléfono y motivo) o desde el detalle
   de una llamada (**Bloquear número**). No cambian las campañas: para no llamar a alguien están las bajas.

### Tu equipo (`/team`)

Las personas del cliente a las que el agente les pasa una llamada o un chat, agrupadas en áreas
([`EQUIPO_TELEFONIA.md`](features/EQUIPO_TELEFONIA.md)). A qué áreas deriva cada
agente se elige en su definición, **Derivación a personas**.

1. **Personas:** nombre, teléfono (para transferirle llamadas; solo Argentina), **Recibe WhatsApp** (le avisamos por
   WhatsApp, a ese mismo teléfono, de los pedidos de sus áreas; sin teléfono no se puede prender) y **Acceso al
   panel** (con email y **Rol en el panel**: Usuario o Admin). Con acceso se crea su usuario y le llega la
   invitación para elegir la clave; la tabla muestra email, rol y si **Nunca entró**, el último ingreso o **Sin
   acceso**. Hace falta un teléfono, un teléfono IP o acceso al panel. El tier limita cuántas personas (el dueño incluido). Con
   llamadas directas, la tabla suma **En el panel**: Disponible (verde), En una llamada (amarillo), No disponible
   (gris) o raya si no tiene usuario. Las personas de un número del equipo se eligen en Números, **Quién atiende**.
   - **Editar:** el email de quien ya tiene acceso es de solo lectura (lo cambia en Perfil con un código); se
     cambian el rol y **Acceso al panel** (apagado cierra su sesión y conserva la persona) y, si nunca entró, se
     **Reenvía la invitación**. No podés quitarte tu propio acceso. **Borrar** a quien tiene usuario borra también
     su acceso.
   - **Teléfono IP:** un teléfono del equipo (Fanvil V50P/V60P, Grandstream GXP1405) que se registra en la central
     de Atentina y recibe las derivaciones y las entrantes de un número del equipo sin usar la línea
     ([`TELEFONOS_IP.md`](features/TELEFONOS_IP.md)); solo recibe, no puede llamar. Al crear la persona se prende
     **Teléfono IP** y al guardar se muestran los datos para cargarlos en la web del equipo (servidor, puerto, TLS,
     SRTP, usuario, clave y códec). Se ven **una sola vez**: si se perdieron, se generan de nuevo. La columna
     **Teléfono IP** de la tabla dice **En línea** (el equipo está registrado), **Fuera de línea** (apagado: las
     derivaciones lo saltean) o **Sin datos** (la central no reportó el estado). El ícono de teléfono de la fila
     (**Teléfono IP**) y la sección **Teléfono IP** de **Editar** (con el usuario y su estado; **Gestionar**, o
     **Agregar teléfono IP** si no tiene) generan los datos si no tiene, **Generan clave nueva** si ya tiene (pide
     confirmación y avisa que el equipo queda fuera de línea hasta cargar la clave nueva; el usuario no cambia) y
     **Quitan** el teléfono (no se puede si la persona queda sin celular ni acceso al panel; el aviso lo dice). Una
     persona solo con teléfono IP se puede elegir en áreas y números. Lo usa solo el Admin.
   - **Solo un Admin del cliente** agrega, edita, borra personas y áreas y maneja los teléfonos IP; un Usuario ve el equipo, las áreas y quién
     está Disponible, y marca su propia disponibilidad.
2. **Áreas:** nombre y qué atiende (lo lee el agente para elegir el área; al editar, **Quién deriva acá** muestra los agentes, números y WhatsApp que derivan a ella, con links), personas en el orden en que se las
   llama (**En orden** o **Rotativa**), timbre por persona (20 s por defecto: el buzón de Claro atiende a los
   ~33 s), horario por día con días cerrados (o **Atiende siempre**), qué hace el agente si la persona corta
   (vuelve con "¿Te puedo ayudar con algo más?" o se despide) y la tecla con la que la persona le devuelve la
   llamada a la IA (2 por defecto; nunca con `*`, que la central de Anura toma como código).
   - **Cómo se avisa:** **Se llama** (se llama a las personas y atiende quien acepta; con una plantilla o un texto de
     WhatsApp se les avisa además) o **Solo aviso por WhatsApp** (una plantilla o texto a una sola persona, la primera
     con «Recibe WhatsApp», sin esperar que acepte; el agente le dice a la persona que ya avisó). El timbre y la tecla
     de vuelta no se ven en un área de aviso.
   - **Conectar al atender** (solo con **Se llama**; apagado por defecto): para una centralita o IVR. La llamada se
     conecta apenas atiende y el pasajero escucha el mensaje de la central y marca el interno con el teclado: no hay
     aviso a la persona (no le llega el resumen) ni tecla 1. La primera que atiende queda conectada, aunque sea un
     buzón, así que va en un área con una sola persona. La espera en la cola de la central consume minutos del plan;
     si alguien de la central marca la tecla de vuelta, vuelve el agente. El `*` que marque el pasajero llega a Anura
     y puede cortar otra llamada de la cuenta. La fila dice "· conecta al atender". Con la opción prendida y sin
     persona de «Si nadie atiende», el mensaje **Aviso a la persona del equipo** no se muestra (con persona de
     respaldo vuelve, porque lo usa ella); lo guardado se conserva.
   - **Pasarle las llamadas del agente a una central:** un área con un solo miembro (la persona de la central, con
     **Recibe WhatsApp** apagado, para que no le llegue además el aviso), **Conectar al atender** prendido y la
     **Tecla para devolverle la llamada a la IA** distinta de las que use el interno (por ejemplo `#9`; nunca `*`). El
     área tiene que estar en **Derivación a personas** del agente.
   - **Fuera de horario, pasa a:** otra área del cliente (vacío: el agente dice el mensaje).
   - **Si nadie atiende:** **El agente toma el mensaje** (por defecto), **Otra área** o **Una persona** (con teléfono
     o teléfono IP, activa y fuera del área; no entra en la rotación). Un solo destino: para más pasos, encadená áreas.
   - **WhatsApp:** el número que envía (de **WhatsApp**; las cuentas QR van marcadas «· QR») y, en un área de llamada,
     un switch por momento, cada uno con su plantilla aprobada (o un texto libre en una cuenta QR): **Al sonar** (a
     cada persona a la que se llama, sin botón), **Al aceptar** (a quien marca 1 y queda conectada, sin botón) y
     **Rotación por WhatsApp de texto** (solo cuando el agente de WhatsApp deriva un chat; con botón de respuesta
     rápida para aceptar —en QR, respondiendo el mensaje—; sin ella ese agente no deriva al área; en una llamada no se
     usa). Un área de aviso tiene una sola **Plantilla del aviso** (sin botón), o un **Texto del aviso** con una cuenta
     QR: con una cuenta QR no se piden plantillas, cada momento se llena con el texto sugerido del servidor y ofrece
     las variables del área al tipear `{{`, con un aviso de riesgo del canal no oficial; cambiar de cuenta limpia las
     plantillas o textos. El valor de cada `{{n}}` es cualquier
     variable `[a-z][a-z0-9_]*`, en cualquier momento (también `cliente`, el teléfono de quien llama o escribe): el
     campo ofrece las de la plataforma (`area`, `persona`, `cliente`, `nombre`, `resumen`, `horario`), las que asigna
     el pre-call del agente y las de las herramientas de la conversación (sólo si ya corrieron), cada una con qué es y
     cuándo llega, y deja escribir otro nombre. Las del post-call no se ofrecen (corre al terminar y no llega a la
     plantilla). Si el dato no llega, va «-». **Espera por persona** (30 a 3600 s, 120), con la rotación: lo que
     espera a que acepte antes de pasar a la siguiente. Apagar un switch quita su plantilla; con un número elegido
     hace falta al menos un momento prendido.
3. **Mensajes:** cada momento (antes de transferir, el aviso a la persona, no atiende, ocupado, fuera de
   horario, vuelta y despedida; por WhatsApp de texto, además, lo que se le dice al operador y a la persona) tiene un
   texto por defecto; se cambia por área, con `{{area}}`, `{{persona}}`, `{{cliente}}`, `{{resumen}}`, `{{horario}}`,
   `{{nombre}}` y los datos de «Antes de la conversación» (al tipear `{{` aparece la lista con las de derivación y las
   que declaran los agentes del cliente). Los mensajes que salen antes de que alguien acepte solo
   admiten `{{area}}`, `{{persona}}` y `{{horario}}`: la ayuda del campo lo dice, y con otra variable el campo se marca
   con su nombre y no se guarda. **Copiar mensajes de otra área** (si otra área del cliente tiene mensajes propios)
   reemplaza los de esta por los de la elegida, con confirmación si ya había textos; se guardan al guardar el área.

### Campañas (`/campaigns`)

Un lote de contactos al que el agente le escribe por WhatsApp (plantilla o texto con una cuenta QR) o llama. Las respuestas de
WhatsApp las atiende el agente. La lista filtra por canal y estado. **Nueva campaña** ofrece los canales; el
que el plan no incluye aparece deshabilitado con el motivo. Mientras corre o espera su hora, el detalle se
actualiza cada 5 s.

#### Campaña de WhatsApp

Hace falta un número conectado: con su propia cuenta (el cliente) y una plantilla aprobada, o por QR (no
oficial) y un texto. Las cuentas QR van marcadas «· QR» en "Número que envía".

1. **Plantilla:** en WhatsApp > Plantillas > **Nueva plantilla**, categoría Marketing para prospección, con
   botón de enlace (ej. "Probar la demo" → la landing) y el botón "No me interesa". Esperar a que Meta la
   apruebe. Con una cuenta QR no se piden plantillas: el cuerpo es un texto libre con la baja sugerida, un
   campo **Dato para {{n}}** por cada variable, la vista previa y un aviso del riesgo del canal no oficial
   (bloqueo sin apelación, tope de envíos compartido con las respuestas y reserva para que se pueda responder).
2. **Nueva campaña:** nombre, número que envía, plantilla (o el texto), agente que responde (vacío: el del
   número), horario (hora de Argentina) y mensajes por minuto. Contactos en CSV con encabezado: `telefono,nombre`
   y una columna más por cada variable de la plantilla (pegado o en archivo); con la cuenta QR los `{{n}}` se
   completan con el dato del contacto elegido. Al crearla muestra cuántos entraron y los que quedaron afuera,
   con el motivo.
3. Queda en **Borrador**: revisar el mensaje y los contactos y usar **Iniciar envío**. **Pausar**,
   **Retomar envío**, **Agregar contactos** (en borrador o pausada) y **Cancelar campaña** (los pendientes
   no se mandan).
4. **Totales:** enviados, entregados, leídos, respondieron, fallidos (con el motivo por contacto) y bajas.
   Un click en un contacto que respondió abre su conversación.
5. **Pausada automáticamente:** Meta pausó la plantilla, frenó el número o rechazó el token. El motivo
   aparece arriba; resolverlo y **Retomar envío**.
6. **Bajas:** quien responde "No me interesa" o "Baja" no recibe más campañas del cliente. Se pueden cargar
   o sacar a mano en la tarjeta **Bajas**.

Meta cobra cada plantilla entregada a la cuenta del número. Conviene escribirles solo a quienes aceptaron
recibir mensajes: muchos bloqueos bajan la calidad del número y su límite de envío.

#### Campaña de llamadas

1. **Nueva campaña > Llamadas:**
   - **Agente que llama**, **número de origen** (uno del cliente: es el que ve el destinatario) y **voz**
     (vacío: la del agente).
   - **Finalidad:** comercial, cobranza, turnos o aviso. Una **comercial** exige marcar "Confirmo que filtré la
     lista contra el Registro No Llame" (Ley 26.951; es responsabilidad del cliente).
   - **Destinatarios:** contactos elegidos de la agenda o un CSV (que también los carga en la agenda).
   - **Variables:** al elegir agente y CSV, la tabla **Variables que espera el agente** elige de qué columna del
     CSV sale cada variable (la que coincide con el nombre normalizado viene elegida). Lo que no se elige usa el
     default del agente (o llega vacío) y la columna que ya tenía ese nombre se quita del CSV para que valga el
     default. Avisa, sin bloquear: la variable sin default ni columna, las columnas que no van a ninguna variable
     (llegan igual con su nombre normalizado) y las que la API ignora (nombre inválido, repetidas o más de 30). Los
     contactos de la agenda solo traen nombre, teléfono y email.
   - **Horario:** desde, hasta, días y, opcional, **Inicio programado** y **Termina como máximo**. Fuera de
     horario (o en un feriado de `CAMPAIGN_HOLIDAYS`) no llama.
   - **Llamadas:** de a una, o en paralelo hasta el tope del plan; intentos por contacto, minutos entre intentos
     y en qué resultados se vuelve a llamar (no atendió, ocupado, contestador, falló).
   - **Seguimiento por WhatsApp** (si el plan lo incluye): número, plantilla aprobada (o texto con una cuenta
     QR, con el dato de cada `{{n}}`, la vista previa y el aviso de riesgo del canal no oficial), dato de cada
     `{{n}}`, en qué resultados se manda y agente que responde. Se le escribe a quien no atendió tras el último
     intento.
   - **Webhook:** URL https pública. Si no se carga un secreto se genera y **se muestra una sola vez**.
2. Queda en **Borrador**: **Iniciar**, **Pausar**, **Retomar** y **Cancelar** (los pendientes no se llaman). **Editar** en
   el borrador y la pausada.
3. **Variables:** las columnas del CSV que no son teléfono, nombre, email ni notas llegan a la llamada como
   variables con su nombre normalizado (`Nombre Cliente` → `nombre_cliente`), igual que el nombre, el teléfono y el
   email del contacto. El mapeo de la tabla de arriba decide qué columna alimenta cada variable del agente.
4. **Detalle:** barra de avance, ritmo y tiempo estimado; tarjetas por resultado (atendió, no atendió,
   ocupado, contestador, número inválido, rechazó, falló); indicadores (tasa de contacto,
   duración, minutos) y atendidas por hora del día, para elegir el horario; seguimiento; y la tabla de
   contactos, filtrable; un click en la fila abre su conversación. **Descargar reporte** baja el `report.csv`.
5. **Pausada automáticamente:** sin minutos o tope de llamadas del plan, agente archivado, número de origen
   suspendido o 10 intentos seguidos fallidos (Anura o el trunk caídos). El motivo aparece arriba; resolverlo
   y **Retomar**.
6. **Bajas:** el teléfono de un contacto que responde "No me interesa" a una campaña o que se da de baja a
   mano (Tus clientes, Bajas) ninguna campaña de llamadas del cliente lo vuelve a marcar.

El contestador se detecta por lo que dice (frases como "deje su mensaje"): puede equivocarse con un humano.

### Números (cliente, `/account`)

- **Consumo:** está en **Reportes > Consumo** (junto con síntesis, transcripción y LLM).
- **Números:** editás la etiqueta y **quién atiende** cada número: un agente tuyo o el equipo, con sus personas,
  timbre, horario y respaldo (ver [Números de teléfono](#4-números-de-teléfono-números)). Asignar y liberar
  números lo hace el admin.
- **API keys:** crear y revocar.
- **Llamadas del equipo:** switch **Avisar que la llamada se graba**. Las llamadas que hace el equipo desde el
  panel y las que atiende en un número del equipo se graban siempre; con el switch prendido (apagado por
  defecto), al empezar suena "Esta llamada está siendo grabada." Avisar a quien llama y tener su
  consentimiento es responsabilidad de tu empresa. Está atenuada en los planes sin llamadas directas.
- **Contenido de la API:** switch **Guardar el contenido de la API y de las pruebas de voz** (prendido por defecto)
  y **Se borra a los** 7, 30 (por defecto), 90, 180, 365 días o **Indefinido** (avisa que no vence y ocupa disco
  hasta que lo borres). El plazo rige también para lo ya guardado; apagar el switch no borra nada. Muestra
  cuánto hay guardado ("42 pedidos, 1,2 MB"). Lo editan el cliente y el admin, en la ficha del cliente
  (Consumo y datos) y entrando como el cliente. Se ve y se borra pedido por pedido en **Uso de la API**.

### Plan (cliente) y Cobros (admin)

Registro y cobro por transferencia ([`COBROS.md`](features/COBROS.md)):

- **Registro:** el cliente se da de alta en `atentina.com.ar/registro` (con su clave y su celular) y entra directo al
  panel, en el tier Free (el público con precio 0, que tiene que existir en Tiers). Si eligió un plan pago,
  va a pagarlo con tarjeta (`/plan/pagar`).
- **Tiers que se venden:** en el formulario del tier, "Precio por mes" y "Público". Vacío = no se vende
  por el dashboard; 0 = gratis.
- **Plan (`/plan`, cliente):** datos para la factura y planes con precio; cada plan lista, después de lo de llamadas, sus minutos de texto
  a voz y de transcripción por mes (sin límite si no tiene tope; no se listan si valen 0) y su chat web ("Chat web en 1 sitio,
  30 conversaciones por mes" o "sin límite"; no se lista si el plan no lo incluye). Entrando como el cliente es de solo lectura. Se pagan con **tarjeta**
  (débito automático de Mercado Pago, se activa en el momento; con uno activo, cambiar de plan no pide la
  tarjeta) o por **transferencia** (ve los datos bancarios y manda el comprobante por email).
- **Lo que el plan no incluye** ([`ARQUITECTURA.md`](ARQUITECTURA.md#funciones-por-plan)): el cliente ve
  un candado en la navegación (Llamadas del agente, WhatsApp, Tus clientes, Teléfono del equipo, Tu equipo, Campañas) y, en esa pantalla, un aviso
  con borde amarillo, en qué planes está ("Disponible en los planes Mostrador y Sucursal") y "Mejorar mi plan"; lo de abajo queda atenuado y sin responder. Con plan gratis, "Free"
  al lado de Plan. Sale de los campos del tier (minutos del plan y números, canales de campañas, contactos,
  equipo, links y la casilla **WhatsApp**) y de los ajustes del cliente: un ajuste abre la función. Sin
  minutos del plan, la pantalla Llamadas del agente queda bloqueada.
- **Ficha del cliente, tarjeta "Plan pago" (admin):** "Registrar pago" activa o renueva el plan por un
  mes; "Rechazar pedido" o "Pasar al gratuito" lo corta.
- **Cobros (`/admin/billing`, admin):** planes pagos y pedidos abiertos, y pagos para facturar ("Marcar facturado").
- **Olvidé mi clave:** link en el ingreso (`/forgot-password`); manda un link nuevo por mail.

### Mi perfil (`/profile` y `/admin/profile`)

Ícono de usuario arriba a la derecha, al lado de "Salir".

En soporte (entrando como un cliente) el perfil es de solo lectura: es el del cliente, no el tuyo; el tuyo está en
`/admin/profile`.

- **Tus datos:** el nombre (sale en los mails).
- **Email de ingreso:** escribís el nuevo y "Mandar código"; el código de 6 dígitos llega al email **actual** y
  con él se confirma el cambio.
- **Clave:** "Mandar código", y con el código del mail elegís la nueva (al menos 10 caracteres).
- El código vale 15 minutos y una sola vez. Al cambiar el email o la clave se cierran las otras sesiones
  abiertas; la de esta pestaña sigue.

## Problemas frecuentes

| Síntoma | Causa y solución |
|---|---|
| Las entrantes suenan y cortan ("ocupado") | El número no tiene agente, o está libre; o lo atiende "Equipo sin personas" y no tiene agente. Elegí quién atiende en Números o en la ficha del cliente. Log del agente: `no tiene cliente o agente asignado`. |
| Una entrante escucha "no podemos atender tu llamada" | El tier no deja: tope de simultáneas, de llamadas por hora, día o mes, minutos del plan agotados o cliente inactivo. Mirá el consumo del cliente. |
| Todas las entrantes van al mismo agente | No llega el número marcado y cae al principal (`ANURA_DID`). Mirar el log de Asterisk (`Entrante de Anura: ... (marcado: ...)`) y que cada número tenga su agente. |
| "Llegaste al límite…" al llamar | Tope del tier. Esperá que terminen llamadas, subí el tier o el tope. |
| Un número nuevo no recibe llamadas | No entró al trunk de LiveKit (ver el log de `app`; se arregla con `make livekit-sip`), o Anura no lo entrega a esta troncal. |
| "Conectar WhatsApp" (Embedded Signup) abre y se cierra, o da error de dominio | Solo con `WA_EMBEDDED_SIGNUP=true`. Se entró por `http://` o por un dominio que no está en la app de Meta: usar `https://app.atentina.com.ar`. |
| Un número de WhatsApp con app propia no recibe mensajes | La URL del webhook y el verify token (**Datos del webhook**) no están pegados en la app de Meta, o falta suscribir `messages`. |
| Un número de WhatsApp queda "Pendiente" | Falló la suscripción o el registro en Meta (ej. PIN de dos pasos incorrecto, 133005): **Reintentar suscripción** o **Reintentar registro** con el PIN correcto. |
| Un admin no encuentra herramientas, WhatsApp o campañas en su menú | Son del panel del cliente: **Entrar como el cliente** desde su ficha. |
| La prueba de voz o el chat por texto dan error | El TTS o el LLM no responden (`make health`). |
| Una conexión de modelos "falló la prueba" | El detalle lo dice: clave inválida, modelo inexistente o URL incorrecta (OpenAI compatible), límite del proveedor o sin conexión. Corregí y volvé a **Probar**. |
| Un agente con modelo propio contesta con el servidor Atentina | El proveedor falló y el agente tiene el respaldo activado: mirá en el detalle de la conversación el motivo (`fallback_reason`). Si la conexión se dio de baja, también. |
| El navegador dice "El micrófono está bloqueado" al llamar o atender | No deja usar el micrófono en la página. Candado de la barra de direcciones, Micrófono, Permitir, y volvé a llamar. Si dice "No encontramos un micrófono" o "El micrófono está en uso", conectá uno o cerrá la otra aplicación que lo usa. |
| "Todas las líneas están ocupadas" al llamar (`no_channel`) | No hay canales libres en la troncal de Anura para marcar. Probá en unos minutos; si es siempre, mirá las llamadas activas (Conversaciones, filtro En vivo) y el tope de canales de la cuenta de Anura. |
| "Falta aceptar las condiciones nuevas" (`terms_pending`) | Las llamadas directas exigen la versión vigente de las condiciones y la política de privacidad, y el cliente todavía no la aceptó. Un usuario del cliente (no el admin en soporte) las acepta en el aviso **Condiciones del servicio** al entrar al panel. Mientras tanto no se llama, no se atiende y no se puede poner un número en el equipo; las entrantes de un número del equipo van a su agente. |
| "Tu plan no incluye llamadas directas" | El tier no tiene **Llamadas directas** (el Free). **Mejorar mi plan**, o el admin lo prende en Tiers. La saliente además necesita minutos del plan. |
| "No tenés un número para llamar" | El cliente no tiene números asignados: los asigna el admin (Números). |
| No suena el timbre de una entrante en el panel | **Disponible** apagado, o el panel (pestaña) cerrado: solo suena con el panel abierto y Disponible prendido (se apaga solo sin señal de la pestaña por un minuto). Tu usuario tiene que estar en Tu equipo (**Acceso al panel**) y la persona, en el número (**Quién atiende**, **Suena primero**). Con **En su teléfono** primero, suena en el teléfono y recién después en el panel. Si el navegador no deja sonar, queda el aviso en la barra de abajo: hacé un clic en la página una vez. Estando en otra llamada no suena. |
| Una entrante del equipo cae al agente, al mensaje o se corta | Nadie atendió o es fuera de horario (`team_no_answer`, `after_hours`): se aplica **Si nadie atiende o es fuera de horario** del número. También si el número está en el equipo pero sin personas activas con teléfono (celular o teléfono IP) o usuario del panel. |
| Se escucha el eco de la propia voz en una llamada del equipo | Usá auriculares. |
