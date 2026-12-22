# riosegundo-analisis v3

Estado: borrador

## Pedido

Textual del usuario (25-nov-2026): "Cambia el video: el precio tiene que ser lo último que se vea. no mostramos la
pantalla de agendamos una reunion al final."

- La escena de costo ("Cuatro cifras, sin sorpresas" y las cuatro tarjetas) pasa a ser la última, después de la
  conclusión. Orden: intro → dos vías → qué es una campaña de Meta → cómo se implementa → resultado → conclusión →
  costo.
- Se elimina la pantalla de cierre "¿Agendamos una reunión personalmente?" y su locución; no se agrega otra CTA ni
  contacto nuevo.
- Puente de entrada al costo: "Y el costo, en detalle:" (sin contenido nuevo ni repetir cifras).
- Se mantiene todo lo de la v2: h1 del PDF v5, sin "paralelo", `gonzalo` en la segunda vía y la aclaración del costo
  de Meta. La v2 quedó cerrada con su fuente antes de tocar el código.

## Qué cambió respecto de la v2

- `timeline.ts`: las escenas se reordenan (el costo al final) y desaparece `cierre`; se quita la voz a13.
- `Video.tsx` y `escenas.tsx`: se elimina el componente `Cierre`; el índice de la portada queda en el orden nuevo
  ("Las dos vías, la campaña, el resultado, el costo").
- `guion.json`: a7 empieza con "Y el costo, en detalle:" como puente; se elimina a13.
- `costos.tsx`: al ser la última escena, agrega el fundido a blanco después de la voz (0,8 s) y muestra las cuatro
  tarjetas juntas en el tramo de teléfono, para que el presupuesto completo quede hasta el final.
- Duración: 100,6 s (v2: 104,8 s).

## Locución

- **Voces:** `paula` en 11 líneas y `gonzalo` en una (la segunda vía). 88,4 s de voz; video de 100,6 s.
- **TTS y STT:** los de server2 por el proxy (`TTS_URL=http://192.168.1.98:8100/tts/v1`,
  `STT_URL=http://192.168.1.98:8100/stt/v1`), porque el TTS local de .99 está parado. `--tomas 4`.
- **Línea regenerada:** a7 (puente + aclaración de Meta), 13,52 s, fidelidad 0,89 (el STT escribe las cifras como
  números; la toma se oyó completa en la transcripción). El resto se conservó de la v2.
- **`ganancia_db` −2,2:** a medir en la mezcla.

## Controles

- `npx tsc --noEmit` sin errores.
- Cuadros de prueba en `scratch/videos/riosegundo-v3/`: conclusión (~70 s), entrada al costo (~78 s), costo con las
  cuatro tarjetas (~97 s) y fundido final (~100,3 s); sin texto cortado.
- `grep -rni "agendamos\|personalmente"` en el guion y el código: sin coincidencias.
- `make video-revisar` con tramos en los cortes nuevos: **100,6 s**, **−16,8 LUFS** integrados, hojas cada 2 s y la
  transcripción completa por tramo. La transcripción confirma el orden (intro, dos vías, campaña, implementación,
  resultado, conclusión y costo) y no aparece "agendamos una reunión".

## A revisar antes de mostrarlo afuera

- **Sin cierre ni contacto:** es lo pedido; el video termina en el costo. Si se necesita un contacto al final, hay
  que decidir dónde va sin volver a la pantalla de agendamiento.
- **Costo al final:** las cuatro tarjetas quedan en pantalla en el último tramo (la de 50 llamadas entra con el
  bloque de teléfono) y se funden a blanco después de la voz.
- **"CSV":** el STT lo transcribió "CSV" en la v2; a confirmar de oído en esta versión.
- **Cifras:** todas las del PDF v5; el 93,5 % se dice "de los internautas mayores de 16".
