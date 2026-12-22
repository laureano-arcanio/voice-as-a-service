# riocuarto-propuesta · v5

Estado: borrador

- **Pedidos anteriores:** v1 a v4 en el README del proyecto y sus NOTAS ([v1](../v1/NOTAS.md),
  [v2](../v2/NOTAS.md), [v3](../v3/NOTAS.md), [v4](../v4/NOTAS.md)).
- **Correcciones del usuario (24-nov-2026):**
  1. El h1 "Conocer a sus vecinos, antes de que todos lo pregunten" no tiene sentido: reemplazarlo por
     **"Escuchar a los vecinos, con datos que sirven para decidir."** (datos de encuesta que sirven para gestión y
     decisiones municipales).
  2. Las 50 llamadas **no corren "en paralelo"**: es solo una prueba. Quitar toda mención de paralelismo.
  3. En el Presupuesto, aclarar que el Click-to-WhatsApp tiene además el costo de la **campaña de Meta**, que
     factura **por impresiones** y corre a cuenta del municipio, sin confundirlo con el valor de Atentina por
     conversación.
- **Archivos:** `documento.html` (fuente, copiada de la v4 y editada), `documento.pdf` (2 hojas A4, fuentes de la
  marca incrustadas), `vista-1.png` y `vista-2.png`.
- **Qué cambió de la v4:**
  - **h1:** "Escuchar a los vecinos, con datos que sirven para decidir." (la única mención que quedó de "antes de
    que todos lo pregunten"; el resto del texto complementario ya no la usaba).
  - **Sin "en paralelo":** eyebrow de la segunda vía ("En paralelo, sin cargo" → "Sin cargo"), entrada de la
    sección de la prueba ("sin cargo y en paralelo con la campaña" → "sin cargo") y paso "Salida" de la puesta en
    marcha ("y, en paralelo, las 50 llamadas" → "y las 50 llamadas").
  - **Presupuesto:** la fila de la campaña de Meta Ads ahora dice "A cargo del municipio" con detalle "Meta
    factura por impresiones; referencia: USD 0,6-2,4 por conversación (ARS 930-3.630)" (antes: "A cuenta del
    municipio; se calcula aparte, por otro medio"). Nueva nota al pie de la tabla: "El valor de Atentina
    (ARS 100.000 / 500 conversaciones) no incluye la pauta: Meta factura la campaña aparte, por impresiones."
  - **Ajuste de espacio:** la nota al pie sumó ~3 mm; la línea de fuentes de la hoja 2 pasó a una línea
    ("Fuentes: benchmark Meta Ads AR 2026 (acucgroup); IPA/J-PAL (2015); cotización de Atentina (noviembre
    2026)"), con márgenes de tabla, pconv y pasos compactados; el resto de las cifras quedó exacto.
- **Controles:** `make doc P=riocuarto-propuesta V=5 HOJAS=2` (2 hojas A4 exactas, fuentes de la marca
  incrustadas); vistas a 110 dpi revisadas: nada cortado ni tapado; `pdftotext`: "paralelo" 0, "pregunten" 0,
  "Escuchar a los vecinos" presente, "impresiones" en la fila de Meta Ads y en la nota al pie, y las cifras
  intactas (ARS 100.000, ARS 130.000, USD 0,026, 200-500 por día, 50 llamadas sin cargo); contacto como texto.
