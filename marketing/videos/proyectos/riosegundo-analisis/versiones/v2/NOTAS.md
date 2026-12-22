# riosegundo-analisis v2

Estado: cerrada (25-11-2026)

## Pedido

Correcciones del usuario sobre la v1 (24-nov-2026, textuales):
1. El título "Conocer a sus vecinos, antes de que todos lo pregunten" no tiene sentido. La propuesta v5 del PDF ya
   tiene el h1 nuevo: **"Escuchar a los vecinos, con datos que sirven para decidir."** Usarlo en la intro (voz y
   texto en pantalla). La línea de la intro queda: "En Río Segundo, escuchar a los vecinos con datos que sirven para
   decidir. Proponemos dos caminos."
2. Quitar toda mención a que las 50 llamadas son "en paralelo": rótulo de la tarjeta verde ("En paralelo, sin cargo"
   → "Sin cargo"), a3 ("El segundo, sin cargo: ..."), a6 ("Las cincuenta llamadas son una prueba."), paso "Salida"
   y chip "50 llamadas de prueba".
3. La voz masculina es **gonzalo**, no pablo (a3).
4. En el costo, aclarar que el Click-to-WhatsApp tiene además el costo de la campaña de Meta, que se factura según
   la campaña/impresiones y corre por cuenta del municipio. En pantalla, al pie de las tarjetas: "La campaña de Meta
   se factura por impresiones y va por cuenta del municipio."; en la voz, después de los USD 0,026.

Se mantiene todo lo demás de la v1: cifras del PDF v5, blanco al inicio y al cierre, agente como logo, sin logo ni
datos oficiales del municipio, material de venta. La v1 quedó cerrada con su fuente antes de tocar el código.

## Qué cambió respecto de la v1

- Intro: h1 y locución nuevos (el PDF v5).
- Vías: "Sin cargo" en la tarjeta verde; a3 con `gonzalo` y sin "en paralelo".
- Implementa: a6 cierra con "Las cincuenta llamadas son una prueba."; paso "Salida" y chip "50 llamadas de prueba".
- Costos: se sumó la frase de la campaña de Meta (voz) y la línea al pie de las tarjetas; el pie de página aclara
  que se factura aparte, por impresiones.
- Duración: 104,8 s (v1: 101,1 s), por la frase nueva del costo.

## Locución

- **Voces:** `paula` en 12 líneas y `gonzalo` en una (la segunda vía). 90,7 s de voz; video de 104,8 s.
- **TTS y STT:** los de server2 por el proxy (`TTS_URL=http://192.168.1.98:8100/tts/v1`,
  `STT_URL=http://192.168.1.98:8100/stt/v1`), porque el TTS local de .99 está parado. `--tomas 4`.
- **Líneas regeneradas:** a1, a3, a6 y a7 (el resto se conservó de la v1, con sus WAV). Fidelidades: a1 1,00, a3
  1,00, a6 1,00, a7 0,87 (las cifras las escribe el STT como números; la toma se oyó completa en la transcripción).
- **`ganancia_db` −2,2:** a medir en la mezcla.

## Controles

- `npx tsc --noEmit` sin errores.
- Cuadros de prueba en `scratch/videos/riosegundo-v2/`: portada nueva, tarjeta "Sin cargo" y costo con la línea al
  pie; sin texto cortado.
- `grep -rni "paralelo"` en el guion y el código del proyecto: sin coincidencias (solo queda en la fuente cerrada de
  la v1 y en estas notas, que documentan la corrección).
- `make video-revisar` con tramos en los cortes de escena: **104,8 s**, **−16,8 LUFS** integrados, hojas cada 2 s y
  la transcripción completa por tramo. En la transcripción no aparece "paralelo"; a3 dice "El segundo, sin cargo:
  50 llamadas salientes a adultos mayores" y la toma se generó con `gonzalo` (fidelidad 1,00).
- Sin imágenes generadas (la API de imágenes local está apagada).

## A revisar antes de mostrarlo afuera

- **Blanco, no oscuro:** se mantiene la decisión de la v1 (VIDEOS.md y el PDF blanco).
- **"CSV":** el STT lo transcribió "CSV"/"CSB" según el tramo; a confirmar de oído (si suena mal, "ce ese uve").
- **La campaña de Meta:** se dice "se factura por impresiones y va por cuenta del municipio", como el PDF v5; no se
  da el rango USD 0,6-2,4 por conversación para no sumar detalle. El valor de Atentina no la incluye.
- **Cifras:** todas las del PDF v5. El 93,5 % se dice "de los internautas mayores de 16".
- **Contacto:** el del pie del PDF.
