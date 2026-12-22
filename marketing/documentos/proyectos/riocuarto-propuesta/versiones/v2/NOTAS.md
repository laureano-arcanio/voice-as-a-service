# riocuarto-propuesta · v2

Estado: borrador

- **Pedido de la v1:** ver el README del proyecto y [NOTAS de la v1](../v1/NOTAS.md).
- **Correcciones del usuario (24-nov-2026, textuales):** "Este PDF no es para Roger, no ponemos destinatario final,
  solamente ponemos después del análisis que compartimos, etc. No ponemos datos oficiales que hayas encontrado en
  Internet sobre la municipalidad. Mencionamos arriba que también vamos a hacer o podemos ofrecerles un piloto de
  100 llamadas gratis para ver qué resultado arroja la llamada saliente telefónica directa. Básicamente le vamos a
  ofrecer las dos cosas. Modifico el PDF para que se entienda, porque actualmente está solamente al final y no se
  entiende que es algo separado. Sino comentar inicialmente que existen las dos formas y que la actual y más
  efectiva es a través de los anuncios de meta y WhatsApp, pero que se puede hacer una prueba de concepto con 100
  llamadas gratuitas."
- **Archivos:** `documento.html` (fuente, copiada de la v1 y editada), `documento.pdf` (2 hojas A4, fuentes de la
  marca incrustadas), `vista-1.png` y `vista-2.png`.
- **Qué cambió de la v1:**
  - **Sin destinatario:** el encabezado solo dice "Propuesta · Municipalidad de Río Cuarto"; la entrada es neutra
    ("Después del análisis que compartimos, esta es la propuesta de Atentina para las encuestas ciudadanas").
  - **Sin datos oficiales del municipio:** fuera la población (182.038), el Equipo de Innovación y su chatbot, los
    seguidores de Facebook e Instagram, y todo lo de Roger Fabre y Estadística (también el remate del pie, que era
    su cita). El documento habla del problema y de la solución.
  - **Las dos vías desde arriba:** bloque "Dos formas de llegar al vecino" justo después del h1, con la vía actual
    y más efectiva (anuncios de Meta con Click-to-WhatsApp) y la prueba de concepto de 100 llamadas salientes sin
    cargo en paralelo.
  - **La prueba de 100 llamadas como sección propia** en la hoja 2 ("La prueba de concepto: 100 llamadas salientes,
    gratis"), con target (adultos mayores), qué se mide y para qué sirve, y el cierre "Sin cargo, con informe de
    resultados incluido"; antes era un recuadro al final.
  - La pauta se describe "desde la cuenta de anuncios de Meta del municipio", sin mencionar sus páginas ni
    seguidores; el resto (diagrama, pasos, por qué, cifras, pauta/medición, tamaño del piloto, puesta en marcha) se
    mantiene.
- **Controles:** `make doc P=riocuarto-propuesta V=2 HOJAS=2` (2 hojas, fuentes de la marca); vistas revisadas a
  110 dpi en las dos hojas: nada cortado ni tapado; `pdftotext` confirma el 0800, la web, el mail y el WhatsApp como
  texto y **cero** menciones de Roger, población, Innovación, chatbot, seguidores o Estadística; contacto igual a
  `site.ts`; sin logo ni marca de Río Cuarto; sin precios de Atentina. Iteraciones de armado: la hoja 1 desbordó
  con el bloque nuevo de las dos vías → lead, vías y márgenes compactados hasta que la línea de Fuentes quedó
  libre del pie.
