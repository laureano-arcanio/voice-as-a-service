# Notas — v1

- **Estado:** borrador
- **Pedido (24-nov-2026, Laureano):** PDF de una hoja con todo integrado para la oficina (20+ especialistas):
  0800 con agente que pregunta con quién hablar o qué especialidad y deriva a la central existente o al número
  del profesional; y un número de WhatsApp con agente que, cuando corresponde, envía al profesional una plantilla
  con la minuta del caso y el número del consultante (o un link para ver toda la conversación). Solo las
  soluciones; los detalles de la implementación se ven después de elegir el esquema. Diagrama como en las
  presentaciones anteriores. Plan Sucursal.
- **Qué cambió:** primera versión. Ajustes de Laureano sobre el borrador: sin las tres cifras; sin doble guion
  ("—") en ningún lado; sin la palabra "consultantes" (el bloque izquierdo queda como solo ícono de personas);
  los dos cuadros "Agente Atentina" son uno solo, al que entran el número y el WhatsApp y del que salen
  transferencia (llamada) y minuta (WhatsApp); sin próximos pasos. Después: entradas del diagrama como "0800" y
  "WhatsApp"; la tarjeta de llamadas menciona hasta tres llamadas concurrentes (hoy una sola); la inversión
  muestra el total y, condicionado a pagar 6 meses por adelantado, el precio con 30 % de descuento ($103.600
  por mes; $621.600 el semestre). Después: la inversión pasó a dos cuadros horizontales con el precio grande,
  pago mensual y 6 meses con 30 % de descuento; el cuadro de 6 meses va como oferta (fondo verde del acento,
  badge "30 % OFF", precio en blanco y línea de ahorro: $266.400).
- **Controles:** `make doc ... HOJAS=1` ok; todas las fuentes de la marca; texto copiable (`pdftotext`, contacto
  incluido); vista revisada sin nada tapado por el pie.
- **A validar antes de mandar:** ver README (`../README.md`), en particular el Plus de WhatsApp (packaging nuevo),
  el tope de personas de Sucursal frente a 20+ profesionales, la derivación por WhatsApp sin desplegar y el link
  de conversación (material nuevo).
