# Videos de Atentina

Cómo hacemos los videos animados con locución de nuestro propio TTS: estructura, mensaje y tono, estilo visual,
voces, música, control de las afirmaciones, revisión y versiones. Lo usa el agente
[`videos`](../.claude/agents/videos.md). Los documentos (PDF) siguen [`DOCUMENTOS.md`](DOCUMENTOS.md).

## Dónde está

`marketing/videos/` es un proyecto de [Remotion](https://www.remotion.dev) (React → MP4) con un proyecto por video:

```text
marketing/videos/
  src/Root.tsx              una <Composition> por proyecto, con id = carpeta del proyecto
  src/comun/                lo compartido: theme.ts (tokens y fuentes), ui.tsx (títulos, tarjetas, píldoras,
                            íconos, globos, onda), characters.tsx (personajes y el agente con el logo), code.tsx (ventana de
                            código y de pedidos HTTP), montaje.tsx (escenas, fundidos, locución y música)
  proyectos/<slug>/
    README.md               pedido, público, mensaje, guion por escena, afirmaciones y tabla de versiones
    guion.json              locución: {nota, musica_segundos, lineas: [{id, voz, texto}]}
    src/                    timeline.ts (duración de escenas y momentos de cada voz), escenas y Video.tsx
    versiones/vN/           <slug>-vN.mp4, NOTAS.md y, al cerrarla, fuente/ (código, guion y locución)
  public/                   fonts/, marca/ (logos) y proyectos/<slug>/{vo/, musica.wav}
  scripts/                  voces.py, musica.py, imagen.py, candidatas.py, revisar.py, cerrar.sh
```

Proyectos hoy: [`general`](../marketing/videos/proyectos/general/README.md) (el video de Atentina para empresas),
[`yoizen`](../marketing/videos/proyectos/yoizen/README.md) (técnico, para integradores),
[`transcripcion`](../marketing/videos/proyectos/transcripcion/README.md) (transcripción y voz para call centers) y
[`goldman`](../marketing/videos/proyectos/goldman/README.md) y
[`goldman-analisis`](../marketing/videos/proyectos/goldman-analisis/README.md) (propuesta para un prospecto: Isaías Goldman SA) y
[`baicenter-analisis`](../marketing/videos/proyectos/baicenter-analisis/README.md) (BAIC Center / Grupo Signature, con el formato de su PDF) y
[`sqlamoblamientos-analisis`](../marketing/videos/proyectos/sqlamoblamientos-analisis/README.md) (SQL Amoblamientos, ídem) y
[`cimepa-analisis`](../marketing/videos/proyectos/cimepa-analisis/README.md) (CIMEPA, propuesta técnica con el formato de su PDF) y
[`axiomait-analisis`](../marketing/videos/proyectos/axiomait-analisis/README.md) (Axioma IT, propuesta técnica para un integrador con el formato de su PDF; paula y lucas) y
[`zennonbi-analisis`](../marketing/videos/proyectos/zennonbi-analisis/README.md) (Zennon BI, propuesta de alianza para un partner de Dynamics 365 con el formato de su PDF; paula y lucas) y
[`simtecuida-analisis`](../marketing/videos/proyectos/simtecuida-analisis/README.md) (SIM Te Cuida, 59,6 s y todo en blanco: lo que vimos, las oportunidades y la solución, con el diagrama de la home; paula y gonzalo) y
[`laestrella-propuesta`](../marketing/videos/proyectos/laestrella-propuesta/README.md) (Empresa La Estrella, 84,6 s y todo en
blanco: el PDF de la propuesta, con las etapas y el diagrama de cómo funciona; paula y gonzalo en partes iguales, como diálogo) y
[`experto-analisis`](../marketing/videos/proyectos/experto-analisis/README.md) (Experto Construcción Inteligente, 58,3 s y todo en
blanco: el PDF de la propuesta, con lo que hacen bien, dónde mejorar, la propuesta y el panel; paula y gonzalo) y
[`riosegundo-analisis`](../marketing/videos/proyectos/riosegundo-analisis/README.md) (Municipalidad de Río Segundo, 100,6 s y
todo en blanco: el PDF de encuestas ciudadanas, con las dos vías, la campaña de Meta, el resultado, la conclusión y el costo al final; paula y gonzalo) y
[`primeros-pasos`](../marketing/videos/proyectos/primeros-pasos/README.md) (tutorial vertical 9:16 para clientes: crear un agente y
probarlo con una llamada desde el navegador; el panel recreado en un teléfono, zoom al escribir; solo paula) y
[`derivaciones`](../marketing/videos/proyectos/derivaciones/README.md) (tutorial vertical 9:16 para clientes: cómo
funciona la transferencia de llamadas a personas y cómo se configura; capturas reales del panel en 390 px; paula y pablo) y
[`tutorial-agente-free-mobile`](../marketing/videos/proyectos/tutorial-agente-free-mobile/README.md) (tutorial vertical 9:16
para el plan Free: crear un agente, probarlo, compartir el link para llamar y ver la transcripción; capturas reales
del panel en 390 px; solo paula) y
[`landing-agente`](../marketing/videos/proyectos/landing-agente/README.md) (horizontal para la landing, sin locución y en
loop: el agente con el aro de puntos resuelve las consultas y deriva solo lo importante a una persona del equipo) y
[`mcp-claude-code`](../marketing/videos/proyectos/mcp-claude-code/README.md) (tutorial técnico horizontal, ~90 s, para
YouTube y la documentación: el servidor MCP en Claude Code, instalación con OAuth y una demo con herramientas reales
en una terminal simulada; paula, con subtítulos) y
[`api-desarrolladores`](../marketing/videos/proyectos/api-desarrolladores/README.md) (técnico 16:9 para YouTube y la
documentación: cómo integrar la API, con pedidos y respuestas reales, capturas del panel y subtítulos; paula y gonzalo) y
[`docs-intro`](../marketing/videos/proyectos/docs-intro/README.md) (16:9, 45 s, para la portada de la documentación:
las tres formas de usar Atentina, panel, MCP y API, y dónde está la documentación de cada una; paula y gonzalo, con subtítulos) y
[`tu-propio-agente`](../marketing/videos/proyectos/tu-propio-agente/README.md) (16:9, 93 s, para YouTube y
`/desarrolladores/docs/tu-propio-agente`: el agente del cliente detrás de un endpoint compatible con OpenAI, con la voz
y el teléfono de Atentina; paula y gonzalo, con subtítulos) y
[`meta-review-management`](../marketing/videos/proyectos/meta-review-management/README.md) (16:9, 80 s, para el App
Review de Meta: el uso de `whatsapp_business_management` con capturas reales del panel, cursor y subtítulos en inglés;
sin locución ni música) y
[`yoizen-tu-propio-agente`](../marketing/videos/proyectos/yoizen-tu-propio-agente/README.md) (16:9, 113 s: las 12
diapositivas de la presentación `documentos/proyectos/yoizen-tu-propio-agente` como PNG, con una locución por
diapositiva alternando paula y gonzalo, subtítulos en la línea del pie y música) y
[`llamadas-salientes`](../marketing/videos/proyectos/llamadas-salientes/README.md) (16:9, 89 s, tutorial para YouTube: configurar el número,
cargar el equipo y los contactos y llamar desde el panel y desde la aplicación Teléfono, con capturas reales del panel,
subtítulos y link a `/plataforma/telefono-del-equipo`; paula y gonzalo) y
[`atencion-punta-a-punta`](../marketing/videos/proyectos/atencion-punta-a-punta/README.md) (16:9, 54,7 s, publicitario:
el cliente llama, el agente usa el sistema de la empresa, deriva a su equipo y todo queda registrado, en un diagrama
con los retratos de las voces y un cierre con tildes; paula y gonzalo en partes iguales, con subtítulos) y
[`landing-plataforma`](../marketing/videos/proyectos/landing-plataforma/README.md) (16:9, 46,9 s, para la home de la
landing: la plataforma alrededor del agente, atiende, resuelve, llama, deriva, voces y panel, todo en uno y API y MCP
para desarrolladores; paula y gonzalo en partes iguales, con subtítulos) y
[`landing-panel`](../marketing/videos/proyectos/landing-panel/README.md) (vertical 4:5 desde la v2, 20 s, para una columna
de ~540 px de la home, sin audio y en loop: el panel recreado en cinco momentos, voz, herramienta, derivación, prueba y reportes, con
cursor y, desde la v5, sin texto y con poco zoom) y
[`prueba-imagenes`](../marketing/videos/proyectos/prueba-imagenes/README.md) (prueba interna del pipeline de imágenes
generadas con la API local: 21,8 s, sin locución, dos fotos de día y una placa de marca; no se publica).

## Comandos

| Paso | Comando |
|---|---|
| Instalar (una vez) | `make video-setup` |
| Ver y ajustar en vivo | `make video-studio` |
| Locución (mejor de N tomas) | `make video-voces P=<slug> [IDS="n1 n3"] [TOMAS=4]` |
| Música | `make video-musica P=<slug> [SEG=<s>]` (sin SEG, `musica_segundos` del guion) |
| Imagen fija | `make video-imagen P=<slug> NOMBRE=<archivo> PROMPT="<qué se ve>" [FORMATO=16:9] [ESTILO=caricatura] [PASOS=12] [SEMILLA=n] [EXTRA="<estilo libre>"] [TEXTO=1]` |
| API de imágenes | `make imagenes-up` / `make imagenes-down` / `make imagenes-bench` |
| Render de una versión | `make video P=<slug> V=<n>` |
| Revisión | `make video-revisar P=<slug> V=<n> [ARGS="--tramos 0,6.2,11.4"]` |
| Cerrar la versión | `make video-cerrar P=<slug> V=<n>` |
| Un cuadro suelto | `cd marketing/videos && npx remotion still <slug> ../../scratch/videos/x.png --frame=N --scale=0.5` |

Los cuadros de prueba, hojas de revisión y tomas candidatas van a `scratch/videos/`.

## Cómo se hace un video

1. **Pedido → README del proyecto.** Carpeta `proyectos/<slug>/` (slug corto, en minúscula) con el README: pedido
   textual, público, mensaje en una frase, formato y duración, y el contexto (reunión, prospecto, landing).
2. **Guion.** Tabla de escenas: qué dice la locución y qué se ve. 5 a 13 s por escena; una idea por escena; el
   título de pantalla resume la escena aunque el video se vea sin sonido.
3. **Afirmaciones.** Antes de escribir una cifra o una función, verificarla (ver "Afirmaciones") y anotar la fuente
   en el README.
4. **Locución.** `guion.json` y `make video-voces`. Las duraciones salen de los WAV y fijan el largo de las escenas.
5. **Escenas.** En `proyectos/<slug>/src/`, con los componentes de `src/comun/` y, si hace falta una foto,
   ilustración o personaje, con las imágenes fijas de `public/proyectos/<slug>/img/` (ver "Imágenes fijas"). `timeline.ts` define las escenas
   (`armarEscenas`) y cuándo arranca cada voz; `Video.tsx` usa `<Montaje>`. Registrar la composición en `Root.tsx`.
6. **Cuadros de prueba** de cada escena (`npx remotion still`) y corregir textos cortados o superpuestos.
7. **Render, revisión y notas** (ver "Controles" y "Versiones").

## Mensaje y tono

Sigue [`DESIGN_GUIDELINE.md`](../docs/DESIGN_GUIDELINE.md), sección 10:
- **Español rioplatense con voseo** para empresas ("atiende por vos", "programás la campaña"); con un destinatario
  plural concreto, "ustedes" (video de Yoizen).
- **Categoría:** agentes con IA que atienden a tus clientes. La voz y los canales son la prueba, no la categoría.
  En material para integradores, "agente de voz" está bien porque es lo que integran.
- **Directo y concreto, sin superlativos vacíos ni signos de exclamación** en el texto de pantalla. El diálogo de los
  videos actuales los tiene ("¡Hola, Carolina!", "¡Listo!"): sacarlos en la próxima versión.
- **Estructura de los títulos:** rótulo en mono (`EL PROBLEMA`, `CÓMO VIAJA LA VOZ`) + frase en Bricolage 800 con
  el remate en el acento ("Cada llamada sin atender es un cliente que se va **con la competencia.**").
- **Arco que funciona** (video general): problema → solución → cómo funciona → para desarrolladores → más
  funciones → panel → cierre con la marca. Para integradores: arquitectura → cada API con su caso → datos →
  modelo de operación.
- **Ejemplos genéricos**, no de un rubro, salvo que el pedido sea de un rubro (se cambió "turnos" por una consulta
  de atención en `general` v2).

## Estilo visual

- **Tokens y tipografías** de la landing (`src/comun/theme.ts`): fondo claro con grilla de puntos; acento `#2456e6`;
  Bricolage Grotesque 800 en títulos, Figtree en el resto, IBM Plex Mono en rótulos, rutas y cifras. Las fuentes
  se cargan locales (`public/fonts/`).
- **Todo video empieza y termina en blanco** (desde el 30-oct-2026): intro y cierre con fondo blanco (`C.bg`), logo
  oscuro (`marca/atentina-logo.svg`), rótulo en `accent` y frase en `ink` con el remate en `accent`. Sin fondo oscuro
  en la intro ni en el cierre; los videos anteriores lo tienen y se cambia en su próxima versión.
- **Componentes** (`ui.tsx`, `code.tsx`): `Headline`, `Card`, `Pill`, `Bubble`, `Icon`, `Wave`, `CodeWindow` con
  `Typed` (código que se escribe, coloreado), `Link` (curva punteada que corre).
- **Personajes** (`characters.tsx`): bustos planos de estilo negocios, con el elenco fijo en `CAST` (cliente,
  cliente2, cliente3, dueña, integrador, otro) y poses `phone`, `texting`, `laptop`, `back`. Los personajes que
  hablan mueven la boca con la envolvente de su voz (`vo/envolventes.json`).
- **El agente de Atentina es el logo, no un robot** (decisión del usuario, 21-oct-2026): `AgenteLogo` dibuja la
  marca (aro y tres barras) en un círculo blanco, y las barras se mueven con su voz. La mascota con cuerpo
  (`Mascot`) no se usa más; queda en el código solo por los videos ya entregados (`general`, `yoizen`,
  `transcripcion` y `goldman` v1).
- **Movimiento:** `useCurrentFrame` + `interpolate`/`spring` (`useIn`, `usePop`). Nada de transiciones ni
  animaciones CSS: no se renderizan. Fundido de 8 cuadros entre escenas; la intro se funde 0,6 s sobre la primera.
- **Diagramas animados:** nodos en tarjetas, paquetes que viajan (onda = voz, "Aa" = texto, "{ }" = herramienta),
  el nodo activo se agranda y toma el acento. Que el paquete no vuelva sobre sus pasos y viaje a una velocidad que
  se pueda seguir (una respuesta viaja lo que dura su frase).
- **Velocidad como mensaje:** si algo es rápido, mostrarlo en tiempo real con un cronómetro y el dato medido (el
  tramo escucha → piensa → responde dura 0,9 s reales en `general`).

## Imágenes fijas

Cuando una escena necesita una foto, ilustración, caricatura o personaje que no conviene dibujar en código,
`make video-imagen` llama a la API de imágenes local (vLLM-Omni + Qwen-Image-2.1, en el host de desarrollo,
`:8210`) y deja el PNG en `public/proyectos/<slug>/img/`. En la escena se usa con
`staticFile("proyectos/<slug>/img/<nombre>.png")`.

Límites (los aplica el script): lado máximo **1024 px**, área máxima **1024x1024** y **12 pasos** por imagen.
El costo escala con píxeles × pasos: 1024²/12 ≈ 18 s y 576x1024/12 ≈ 9 s en la RTX 3090 del entorno (medido,
19-nov-2026). Los tamaños son nominales: encuadrá con `objectFit` en Remotion.

| Formato | Tamaño | Uso típico |
|---|---|---|
| `1:1` | 1024x1024 | avatar, tarjeta, ícono grande |
| `16:9` | 1024x576 | fondo de escena horizontal |
| `9:16` | 576x1024 | story, tutorial vertical |
| `4:3` / `3:4` | 1024x768 / 768x1024 | foto de apoyo |
| `4:5` / `5:4` | 832x1024 / 1024x832 | feed vertical / ficha |
| `3:2` / `2:3` | 1024x672 / 672x1024 | foto clásica |
| `2:1` / `21:9` | 1024x512 / 1024x448 | banda ancha de fondo |

| Estilo | Qué hace |
|---|---|
| `foto` | fotografía editorial, luz natural, 50 mm |
| `ilustracion` | vector plano, colores planos, márgenes |
| `caricatura` | caricatura amable, rasgos exagerados, contorno grueso |
| `3d` | render 3D estilizado, luz de estudio |
| `anime` | línea limpia, cel shading |
| `linea` | line-art minimal de un solo color |
| `isometrico` | isométrica plana |
| `storyboard` | boceto en blanco y negro, marcador |
| `pixel` | pixel art de 16 bits |
| `marca` | gráfica de marca: fondo blanco, grilla de puntos, azul `#2456e6` |

Con `EXTRA="..."` se reemplaza el estilo por texto libre.

Reglas:

- **El texto y los rótulos van en Remotion** (`Headline`, `Card`), no dentro de la imagen: el modelo deforma
  palabras largas. Solo con `TEXTO=1` y 1–3 palabras ("ATENTINA" sale bien); el resto de la escena se rotula
  con componentes.
- **Sin caras de personas reales ni logos, pantallas o personajes de terceros.** Los personajes son propios y
  no imitan marcas.
- **Mirá el PNG con `Read` antes de usarlo.** Si no sirve, cambiá la semilla (`SEMILLA=`) o el prompt; la
  semilla, el prompt final, el tamaño, los pasos y el tiempo quedan en `proyectos/<slug>/imagenes.json`.
- **La API es un servicio en vivo del entorno de desarrollo**: no la reinicies ni lances pruebas de carga. Si no
  responde, avisá (no hay failover). Se levanta con `make imagenes-up` y se apaga con `make imagenes-down`
  ([`marketing/imagenes/`](imagenes/README.md)).

## Voces y pronunciación

El TTS es `vllm-tts` (Qwen3-TTS con 41 voces argentinas, [`TTS_FINETUNE.md`](../docs/TTS_FINETUNE.md); catálogo en
`tts/finetune/voces.tsv`). Se usa en vivo: pocos pedidos, sin reiniciarlo, y siempre con una voz del checkpoint
(sin `voice` se cae el engine).

| Papel | Voz | Por qué |
|---|---|---|
| Narradora principal | `paula` | Mujer, WER 2,6 %, 17,1 car/s. Decisión del usuario, 22-oct-2026 (CIMEPA v2) |
| Narrador secundario | `gonzalo` | Hombre, WER 4,2 %, 16,7 car/s. Decisión del usuario, 23-oct-2026 (después de `derivaciones` v1). Para algunas líneas: contrapunto, ejemplos, la voz "del cliente" o un dato a destacar; no alternar línea por línea |
| Secundario anterior | `pablo` | Hombre, WER 2,8 %, 18,5 car/s; de CIMEPA v2 a `derivaciones` v1 |
| Narrador anterior | `lucas` | Hombre, WER 1,9 %, ritmo pausado (15,1 car/s); hasta CIMEPA v1 |
| Asistente (Atentina) | `valentina` | La de más variación de tono entre 14 voces de mujer (±2,8 semitonos; `sofia`, ±1,9) |
| Cliente | `carolina` | WER 1,8 %, distinta de la asistente |

- **Elegir una voz:** `python3 scripts/candidatas.py voces` genera la misma frase con varias voces y ordena por
  variación de tono (más variación, menos robótica). Las tomas quedan en `scratch/videos/candidatas/` para
  escucharlas: la decisión final es de oído.
- **Mejor de N tomas:** el TTS varía en cada toma. `make video-voces ... TOMAS=4` transcribe cada toma con nuestro
  STT y se queda con la más fiel al texto. Una fidelidad menor a 0,97 es para escuchar o regenerar.
- **Ortografía normal en la locución** (decisión del usuario, 21-oct-2026, después de escuchar `goldman` v2: las
  tildes forzadas en la sílaba tónica sonaban mal en general). Solo se fuerza una grafía puntual cuando el usuario
  la pide; esas van en la tabla. Para probar variantes, `scripts/candidatas.py` con un grupo propio y dos tomas por
  texto, y dejar las tomas para escuchar: el STT no distingue dónde cae el acento.
- **Nivel:** `"ganancia_db": -2.2` en `guion.json` baja la locución (una voz más fuerte que `lucas` saca la mezcla
  de −16 LUFS: con `laura`, −13,9 sin ajuste y −16,1 con −2,2 dB; sqlamoblamientos-analisis v4, voz descartada por
  cómo suena: no se recomienda para videos). Con `lucas` no hace falta; con `paula` y `gonzalo`, medir el LUFS de la mezcla y ajustar si sale de −16 ± 1,5.
- **Velocidad:** `"velocidad": 1.1` en `guion.json` acelera cada línea con `ffmpeg atempo` (no cambia el tono)
  después de elegir la toma; las duraciones y envolventes salen del audio acelerado. Sin el campo, 1,0.
- **Grafías que funcionan:**

| Se dice | Se escribe en `guion.json` | Nota |
|---|---|---|
| API (como en español, "ápi") | `ápi` | Decisión del 20-oct-2026; "ei-pi-ai" sonaba mal |
| JSON (en inglés) | `yéison` | |
| OpenAI (en inglés) | `ópen, ei, ái` | Con comas; regenerar si el STT oye "Open LI" |
| Nombres que el TTS dice mal | no decirlos | "Yóisen" salió "Joyce": el nombre va escrito en pantalla |
| Números y horas | en palabras | "a las diez", no "10:00" |
| clasifica | `clasifíca` | Pedido del usuario (goldman v3) |
| Goldman | `Goldman` | Sin tilde: con `Góldman` el STT oyó "Colman" en una de dos tomas |
| BAIC ("báic") | `Báic` | Escrito `BAIC`, el TTS dijo "Bic", "Big" o "Vice" en la frase; con `Báic`, 4 de 4 tomas bien (baicenter-analisis) |
| SQL ("ese-cu-ele", como lo dicen ellos) | `Ese Cu Ele` | Escrito `SQL`, una de dos tomas el STT oyó "Squell"; el STT no distingue las letras en español de las en inglés, así que se fuerzan (sqlamoblamientos-analisis, a confirmar de oído). Con `laura`, escrito `SQL` el STT oyó "esquel" y "Esquele" (2 de 2); con `Ese Cu Ele`, "ese cuele". **`laura` no se recomienda para videos:** el usuario la descartó por cómo suena (sqlamoblamientos-analisis v4 → v5). Con `paula`, escrito `SQL` el STT oyó "Esquivel" y "Esquel" (2 de 2); con `Ese Cu Ele`, "SQL" y "ese Q, el" (prueba de voz, v6) |
| CIMEPA | `CIMEPA` | Escrito normal: 4 de 4 tomas el STT oye "Cimepa" (también con `Cimepa`); `Simepa` no hace falta (cimepa-analisis). Con `paula`, también "Cimepa" (6 de 6, v2) |
| Axioma, Odoo, CRM, webhook, TodoTurnos | escritos normal | axiomait-analisis v1, con `paula` y `lucas`: el STT oye "Axioma" en las tomas elegidas, pero "Acción Maya" en 1 de 2 candidatas y "En Acción" en el video mezclado (a confirmar de oído); "Odoo" sale "Odoo", "Odo" u "odú"; "CRM" sale "CRM" o "cierreme" (ce-erre-eme); "webhook", bien en las tomas elegidas ("Workhook" en 1 de 2 candidatas) |
| Zennon, Dynamics, Dataverse, Power Automate, Power BI, KickStart, Sales, Customer Service, Field Service, Customer Insights | escritos normal | zennonbi-analisis v1, con `paula` y `lucas`: el STT oye "Xenon" por "Zennon" en todas las tomas y una vez "Zenón" (a confirmar de oído cómo lo dicen ellos); "Dataverse" sale "Dataverses" o "Detaverses"; "KickStart", "Kickstart"; "Dynamics", bien (lucas, "Dynamic Sales" en 2 de 2 candidatas); "Power Automate" y "Power BI", bien salvo una candidata ("Paolo Automate", "Power B"). **"Journeys" con `lucas` salió "SORNAYS":** no se dice, va escrito |
| MCP ("eme ce pe") | `M C P` | Escrito `MCP`, con `paula` el STT oyó "MP" y "MTF"; con `M C P`, "MCP" en 2 de 2 (mcp-claude-code, a confirmar de oído) |
| Claude Code | escrito normal | Con `paula`, el STT oye "Cloud Code" (y una vez "ClubeCode"): a confirmar de oído. Los nombres de las herramientas y el comando no se dicen: van en pantalla |
| SDK ("ese de ká") | `ese de ká` | api-desarrolladores v1, con `paula`: el STT oye "SDK" en las tomas elegidas (una candidata, "S de K"); a confirmar de oído. Plural de API: `ápis` (el STT oye "APIs") |
| endpoint, streaming, key | escritos normal | tu-propio-agente v1, con `paula`: el STT oye "endpoint" y "streaming" en todas las tomas (a confirmar de oído). Con `gonzalo`, "una key de llamadas" salió "un aquí" y "la key", "la que": se dijo "una ápi key" (el STT oye "API Key"). `end_call` y `transfer_call` no se dicen: van en pantalla |
| headers | escrito normal | yoizen-tu-propio-agente v1, con `paula`: el STT oye "headers" (4 de 4 tomas elegidas con fidelidad 1,00); a confirmar de oído |
| SIM Te Cuida, DNI, CABA, 0800 | `SIM Te Cuida`, `DNI`, `CABA`, `cero ochocientos` | simtecuida-analisis v1, con `paula`: el STT oye "SimTecuida", "DNI", "Cava" (mismo sonido) y "0800"; a confirmar de oído |
| Experto (nombre de la empresa) | escrito normal, con coma después: `En Experto, ya…` | experto-analisis v1, con `paula`: sin la coma ("En Experto ya hicieron") el STT oyó "En expertos"; con la coma, "En experto" (a confirmar de oído) |
| Pausas | con puntuación | Comas y puntos marcan las pausas ("Actualmente, un solo número…") |

- **El STT no distingue "voz" de "vos":** esa diferencia en la transcripción no es un error de la toma.

## Música

`scripts/musica.py` sintetiza un pad suave con arpegio y bajo (sin licencias de terceros). Es determinística:
el WAV no se versiona y `make video` la genera si falta. `musica_segundos` del guion tiene que cubrir el video.
La mezcla (`montaje.tsx`) la deja en 0,32 sin voz y 0,12 debajo de la voz; el video queda en ~−16 LUFS.

## Afirmaciones

Lo que se dice o se muestra tiene que ser verdad hoy. Antes de poner una cifra o una función:
- **Estado de cada función:** [`AGENTS.md`](../AGENTS.md) y el plan de cada una dicen si está desplegada. Si no lo
  está, no se presenta como disponible: se marca ("en evaluación") o se avisa en el README y en el mensaje final.
- **Latencia:** la medida en llamadas reales. Consulta de solo lectura:

  ```bash
  docker compose exec -T db psql -U aiva_validate -d aiva_validate -At -c "with t as (select (x->>'total')::float tot
    from call_logs, jsonb_array_elements(latency->'turns') x where created_at > '<desde>' and latency ? 'turns')
    select count(*), percentile_cont(0.5) within group (order by tot), avg((tot<1)::int), avg((tot<1.5)::int) from t"
  ```

  `total` = fin de la frase + LLM + TTS (`app/voice/latency.py`). No incluye la consulta a un CRM o herramienta.
- **Capacidad:** solo lo medido en [`capacity/`](../docs/capacity/README.md) con la configuración vigente. Con Gemma no hay
  CAP: no poner "N llamadas simultáneas".
- **Tiempos de STT y TTS:** los de [`API_INFERENCIA.md`](../docs/API_INFERENCIA.md) y AGENTS.md son en el servidor; desde
  otra red se suma la ida y vuelta.
- **Rutas, campos y código** de la API: copiarlos de `app/api/` y `app/api/schemas.py`, recortados pero reales.
- **Ilustrativo** (números del panel, contactos, ids): se permite y se anota en el README. Nunca logos de terceros
  ni la interfaz de otra empresa imitada: su nombre va escrito y sus pantallas, genéricas.
- **Contacto:** 0800 y links de `landing/src/data/site.ts`.

## Controles antes de entregar

1. **Cuadros:** uno por escena en el momento más cargado; sin texto cortado (en ventanas de código, una línea en
   mono de 19 px entra hasta ~60 caracteres en 690 px), sin superposiciones ni tarjetas que tapen otras.
2. **`make video-revisar`:** duración, volumen integrado (−16 ± 1,5 LUFS), hojas de cuadros cada 2 s y la
   locución transcrita por tramo (con `--tramos` en los cortes de escena). Transcribir el video entero de una vez da
   errores que no están: hacerlo por tramos.
3. **Afirmaciones** del README revisadas contra el código y los datos del día.

## Versiones

- Cada render entregado es una versión: `proyectos/<slug>/versiones/vN/` con `<slug>-vN.mp4` y `NOTAS.md`. La
  primera línea del cuerpo de las notas es `Estado: borrador` o `Estado: cerrada (fecha)`.
- **NOTAS.md:** el pedido textual que la originó, qué cambió respecto de la anterior, la locución, los controles y
  lo que queda por revisar. Y una fila en la tabla de versiones del README del proyecto.
- **Borrador:** se puede volver a renderizar (`make video`) mientras se ajusta.
- **Cerrar** (`make video-cerrar`) copia el código, el guion y la locución a `vN/fuente/` y la congela; `make video`
  ya no la pisa. Se cierra al entregarla afuera o **antes de cambiar el código del proyecto para la versión
  siguiente**: el código del proyecto es uno solo y sin `fuente/` la versión anterior no se puede reproducir.
- Los MP4 no se versionan en git (pesan; se regeneran desde `fuente/`). El código, el guion, la locución, las
  notas y los README sí.

## Trampas

- **Hooks dentro de `map`:** está bien si la cantidad es fija (las listas de cada escena son constantes).
- **Rutas de `staticFile`:** relativas a `public/` (`proyectos/<slug>/vo/...`, `marca/...`).
- **La composición se llama como la carpeta del proyecto**; `make video P=<slug>` la busca por ese id.
- **La intro va última en el DOM** (`Montaje` lo hace) para quedar encima mientras se funde.
- **Duraciones:** `timeline.ts` importa `vo/duraciones.json`; si una locución nueva dura más que su escena, se
  pisa con la siguiente. Ajustar `LENS` después de regenerar voces.
