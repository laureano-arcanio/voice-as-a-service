# Propuesta para el estudio de profesionales (esc. Fernando Cogia) — todo integrado

- **Pedido (24-nov-2026, Laureano):** dos PDFs distintos de una hoja cada uno. Este es el primero: todo
  integrado, para todos los especialistas de la oficina compartida. Un 0800 que recibe las llamadas, las atiende
  un agente que pregunta con quién quiere hablar o con qué especialidad y deriva a la central que ya tienen o al
  número del profesional; y un número de WhatsApp con agente que atiende los mensajes y, cuando corresponde, envía
  al profesional una plantilla con la minuta de la conversación y el número del consultante (o un link para ver
  toda la conversación). Solo las soluciones, sin nombrar lo que no se incluye. Mencionar que los detalles de la
  implementación se ven luego, una vez decidido el esquema. Diagrama similar al de las presentaciones anteriores.
  Plan Sucursal.
- **Destinatario:** esc. Fernando Cogia, para presentar al resto de los profesionales de la oficina compartida.
  Contexto: secretaria que atiende y deriva a 20+ internos; costo ineficiente y llamadas que no le entran a
  Fernando. Segundo PDF del mismo pedido: [`../cogia-escribano/`](../cogia-escribano/README.md).
- **Formato:** A4, 1 hoja. `make doc P=cogia-oficina V=<n> HOJAS=1`.

## Estructura (v1)

1. Hero (promesa), dos tarjetas (llamadas 0800 / WhatsApp con minuta), diagrama de un solo agente en el centro
   (0800 y WhatsApp entran; salen por transferencia a la central o celular, y por minuta por WhatsApp),
   inversión mensual y contacto. Sin cifras, sin próximos pasos (pedido de Laureano).

## Afirmaciones y de dónde salen

- **0,9 s:** latencia escucha → piensa → responde medida en llamadas reales (`marketing/VIDEOS.md`, proyecto
  `general`; mismo dato usado en la propuesta de Yoizen).
- **41 voces:** catálogo del TTS (`tts/finetune/voces.tsv`, landing).
- **24/7:** el agente corre siempre; los horarios se configuran por número y área.
- **0800:** Anura ofrece numeración argentina, 0800 y 0810 (`landing/src/data/site.ts`, FAQ).
- **Precios (24-nov-2026, Laureano):** Sucursal $99.000 (coincide con el tier en producción) + Plus de WhatsApp
  $49.000 hasta 30 números de WhatsApp. **Descuento del 30 % si pagan 6 meses por adelantado** (decisión de
  Laureano): $148.000 → **$103.600 por mes** ($621.600 el semestre).
- **"Hasta tres llamadas al mismo tiempo":** pedido de Laureano para esta propuesta; sin CAP vigente que lo
  respalde, a validar con el test de capacidad antes de la reunión.

## A validar

- **El Plus de WhatsApp es un packaging nuevo** ($19.000 × 5 conexiones en Mostrador, $49.000 × 30 en Sucursal):
  hoy los tiers tienen WhatsApp como booleano del plan, sin ese separado ni ese conteo de conexiones.
- **Tope del plan:** Sucursal permite 10 personas del equipo; las derivaciones por WhatsApp van a 20+
  profesionales. Antes de cotizar, ajustar el tope o el conteo del Plus.
- **Derivación por WhatsApp con plantillas:** probada en local con Meta simulado; sin desplegar ni probar con un
  toque real de botón. La derivación por voz a personas corre en producción con llamadas reales.
- **"Link para ver toda la conversación"** en la plantilla de derivación: material nuevo, a definir en el
  esquema elegido.
- **Alta del 0800:** el número hay que solicitarlo a Anura; sin comprobar trazado con llamadas reales.

## Versiones

| Versión | Fecha | Qué cambió | Estado |
|---|---|---|---|
| [v1](versiones/v1/NOTAS.md) | 24-nov-2026 | Primera versión | borrador |
