# Propuesta para el escritorio de Fernando Cogia — línea y WhatsApp propios

- **Pedido (24-nov-2026, Laureano):** segundo PDF del pedido de dos, de una hoja. Fernando trabaja aparte: un
  número de teléfono propio que recibe llamadas con un agente que atiende, y un número de WhatsApp con agente para
  sus áreas de servicio, que cuando corresponde le envía una plantilla con la minuta de la conversación y el
  número del consultante. Solo las soluciones. Mencionar que los detalles de la implementación se ven luego, una
  vez decidido el esquema. Diagrama similar al de las presentaciones anteriores. Plan Mostrador.
- **Destinatario:** esc. Fernando Cogia. Contexto: sus llamadas pasan por la central del estudio compartido y no
  le entran; quiere línea y WhatsApp independientes. Primer PDF del mismo pedido:
  [`../cogia-oficina/`](../cogia-oficina/README.md).
- **Formato:** A4, 1 hoja. `make doc P=cogia-escribano V=<n> HOJAS=1`.

## Estructura (v1)

1. Hero (promesa), dos tarjetas (llamadas / WhatsApp de sus áreas), diagrama de un solo agente en el centro
   (número y WhatsApp entran; salen por llamada hacia Fernando y por plantilla con minuta), inversión mensual y
   contacto. Sin cifras, sin próximos pasos (pedido de Laureano).

## Afirmaciones y de dónde salen

- **0,9 s:** latencia escucha → piensa → responde medida en llamadas reales (`marketing/VIDEOS.md`, proyecto
  `general`).
- **41 voces:** catálogo del TTS (`tts/finetune/voces.tsv`, landing).
- **Sin panel:** el WhatsApp se conecta por Embedded Signup con coexistencia; Fernando responde desde su WhatsApp.
- **Precios (24-nov-2026, Laureano):** Mostrador $29.000 (coincide con el tier en producción) + Plus de WhatsApp
  $19.000 hasta 5 conexiones. **Descuento del 30 % si pagan 6 meses por adelantado** (decisión de Laureano):
  $48.000 → **$33.600 por mes** ($201.600 el semestre).
- **"Hasta tres llamadas al mismo tiempo":** pedido de Laureano para esta propuesta; sin CAP vigente que lo
  respalde, a validar con el test de capacidad antes de la reunión.

## A validar

- **El Plus de WhatsApp es un packaging nuevo** ($19.000 × 5 conexiones): hoy los tiers tienen WhatsApp como
  booleano del plan, sin ese separado ni ese conteo de conexiones.
- **Derivación por WhatsApp con plantillas:** probada en local con Meta simulado; sin desplegar ni probar con un
  toque real de botón.
- **Embedded Signup:** prendido en producción desde el 16-nov-2026; falta la primera alta real.
- **El número de WhatsApp "actual o nuevo":** si Fernando ya usa el número en la app de WhatsApp Business, la
  alta es por coexistencia; a probar.

## Versiones

| Versión | Fecha | Qué cambió | Estado |
|---|---|---|---|
| [v1](versiones/v1/NOTAS.md) | 24-nov-2026 | Primera versión | borrador |
