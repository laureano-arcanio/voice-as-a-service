# riosegundo-analisis v1

Estado: cerrada (24-11-2026)

## Pedido

El pedido textual del usuario y el guion por escenas están en el [README del proyecto](../../README.md). En una
frase: reemplazar como pieza de venta al PDF `riocuarto-propuesta` v4 (Municipalidad de **Río Segundo**; la carpeta
del documento conserva el nombre viejo), con el mismo mensaje, sin datos oficiales del municipio y sin su logo ni su
marca, en ~75-90 s de voz y 120 s como máximo absoluto.

## Qué es

Ocho escenas: intro (por qué escuchar con datos y los dos caminos), las dos vías (Meta/Click-to-WhatsApp y las 50
llamadas salientes), qué es una campaña de Meta (el diagrama del PDF), cómo se implementa, el costo del presupuesto,
el resultado esperado contra el teléfono, la conclusión y el cierre con la pregunta. La tabla de escenas, tiempos y
qué se ve está en el README.

## Locución

- **Voces:** `paula` en 12 líneas y `pablo` en una (la segunda vía). 87,0 s de voz; video de 101,1 s.
- **TTS y STT:** los de server2 por el proxy (`TTS_URL=http://192.168.1.98:8100/tts/v1`,
  `STT_URL=http://192.168.1.98:8100/stt/v1`), porque el TTS local de .99 está parado. `--tomas 4`.
- **Fidelidades de las tomas elegidas:** 0,65 a 1,00. Las bajas son por cómo escribe el STT los números ("100.000",
  "93,5%", "5 al 7%") y no por la locución; las líneas se verificaron en la transcripción por tramos. En a7 se dijo
  "El costo, en detalle" en lugar de "desglosado" (el STT oyó "deslosado" en la primera pasada); el rótulo en
  pantalla sigue "Cómo se desglosa el costo".
- **`ganancia_db` −2,2:** mezcla en −16,9 LUFS integrados (dentro de −16 ± 1,5).

## Controles

- `npx tsc --noEmit` sin errores.
- Cuadros de prueba de las 8 escenas en `scratch/videos/riosegundo/`: sin texto cortado ni superposiciones (se
  corrigieron la portada, el ARS de las tarjetas y el 60 % → 92 % del resultado).
- `make video-revisar` con tramos en los cortes de escena: 101,1 s, −16,9 LUFS, hojas cada 2 s y la locución
  transcrita completa por tramo.
- No se generaron imágenes: todo se resuelve con tipografía, tarjetas y diagramas (la API de imágenes local está
  apagada).

## A revisar antes de mostrarlo afuera

- **Blanco, no oscuro.** El pedido de escenas decía intro y cierre oscuros; el PDF es blanco (solo la banda de
  contacto es oscura) y VIDEOS.md pide que todo video empiece y termine en blanco. Se hizo en blanco con la
  estructura de la portada del PDF. Si se prefiere oscuro, es un cambio en `escenas.tsx`.
- **"CSV":** en la transcripción del video mezclado el STT oyó "CSB" (en la generación de la toma, "CSV"). A
  confirmar de oído; si suena mal, se dice "ce ese uve" (no hay grafía en la tabla de VIDEOS.md).
- **Cifras:** todas son las del PDF v4. El 93,5 % se dice "de los internautas mayores de 16", como la fuente, no
  "de los argentinos". La pauta de Meta se muestra siempre "a cuenta del municipio, se calcula aparte".
- **Lo que el video no dice, a propósito:** población, intendente y seguidores del municipio; el caso Oppers y la
  referencia de pauta por conversación; el 55 % / 77 % del IVR. Tampoco dice qué está construido.
- **Contacto:** el del pie del PDF (Laureano Arcanio, 0800-220-1233, atentina.com.ar, hola@atentina.com.ar,
  WhatsApp +54 9 351 700-2592).
