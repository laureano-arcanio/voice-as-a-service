# riocuarto-propuesta · v1

Estado: borrador

- **Pedido:** "Hagamos un PDF con una propuesta que le podemos enviar al cliente que explique de manera sencilla cómo
  funciona la estrategia de clic to WhatsApp y cómo se integra con una campaña de marketing que ellos puedan lanzar
  para que luego también podamos medir desde dónde se hizo clic. Explicando por qué esa es la forma correcta para no
  arruinar la cuenta de WhatsApp y maximizar las conversiones. En la propuesta también incluye una demo gratis de 100
  llamadas salientes con un target específico a agente mayor que es la que suele responder por llamada telefónica.
  Incluí detalles de que el costo de la campaña de marketing es a cuenta de ellos, y que esta es la forma más segura
  de asegurarse una alta tasa de conversión. Usa números de las estadísticas que me comentaste anteriormente y
  asegúrate de que no ocupe más de dos páginas."
- **Archivos:** `documento.html` (fuente), `documento.pdf` (2 hojas A4, fuentes de la marca incrustadas),
  `vista-1.png` y `vista-2.png`.
- **Qué es:** propuesta de 2 hojas (restricción dura del pedido, en vez de las 4-6 estándar), con la plantilla y los
  componentes de `base.css` más estilos locales en un `<style>` del documento (tira de quiénes son, diagrama de 4
  cajas, pasos de a cuatro, bloques "por qué" verde/azul, recuadro de la demo con "Gratis, 100 llamadas").
- **Estructura:** hoja 1: promesa, quiénes son, cómo funciona (diagrama + 4 pasos) y por qué es la forma correcta
  (protege la cuenta / maximiza la conversión, con cifras y cierre). Hoja 2: la pauta del municipio vs. la medición
  de Atentina, tamaño del piloto (~500 completas, ±4-5 puntos), demo gratuita de 100 llamadas a adultos mayores
  (estrato de control), puesta en marcha en 4 pasos y pie de contacto.
- **Cambios durante el armado:** la primera versión de la hoja 1 desbordaba el bloque "Por qué" → diagrama más bajo
  (la franja de la ventana de 24 h pasó al caption), lead y bullets más cortos; la línea de Fuentes de las dos hojas
  quedaba tapada por el pie → márgenes y textos ajustados. El caso Oppers se cita como "caso argentino reciente",
  sin nombrar al proveedor.
- **Controles:** `make doc P=riocuarto-propuesta V=1 HOJAS=2` (2 hojas, fuentes de la marca); vistas revisadas a
  110 dpi: nada cortado ni tapado, diagrama legible, cifras con su unidad; `pdftotext` muestra el 0800, la web, el
  mail y el WhatsApp como texto; contacto igual a `site.ts`; fecha del encabezado (noviembre 2026); sin logo ni
  marca de Río Cuarto; sin precios de Atentina (solo la referencia de mercado de la pauta, que es del municipio).
