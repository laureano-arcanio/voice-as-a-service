# riocuarto-propuesta · v3

Estado: borrador

- **Pedidos anteriores:** v1 en el README del proyecto y [NOTAS de la v1](../v1/NOTAS.md); v2 en
  [NOTAS de la v2](../v2/NOTAS.md).
- **Correcciones del usuario (24-nov-2026, textuales):** "Cambiemos la propuesta a cincuenta llamadas salientes.
  Tenemos que incluir el presupuesto de cuánto saldría de hacer esta integración. Para las llamadas telefónicas,
  vamos a decir que el costo es de 130.000 pesos por cada 500 llamadas. Y que se pueden hacer entre doscientas y
  500 por día. Para la integración con meta y whatsapp vamos a decir que hay que calcular por otro medio cuánto
  cuesta la campaña de meta y el costo nuestro sería 100 mil pesos por cada 500 conversaciones (3 o 4 turnos cada
  uno) + 0,026 que cobra meta por mensaje."
- **Archivos:** `documento.html` (fuente, copiada de la v2 y editada), `documento.pdf` (2 hojas A4, fuentes de la
  marca incrustadas), `vista-1.png` y `vista-2.png`.
- **Qué cambió de la v2:**
  - **La prueba de concepto pasa de 100 a 50 llamadas salientes** en todas las menciones (bloque de las dos vías
    de la hoja 1, sección de la hoja 2, paso 3 de la puesta en marcha, línea de fuentes). El resto de la sección se
    mantiene: target adultos mayores, qué se mide y para qué sirve.
  - **Nueva sección "Presupuesto"** en la hoja 2, entre la prueba de concepto y la puesta en marcha, como tabla de
    5 filas: campaña de Meta Ads a cuenta del municipio (se calcula aparte por otro medio; referencia USD 0,6-2,4
    por conversación, ARS 930-3.630), Atentina ARS 100.000 por cada 500 conversaciones (3 o 4 turnos cada una),
    Meta USD 0,026 por mensaje, llamadas salientes ARS 130.000 por cada 500 (entre 200 y 500 por día) y prueba de
    concepto 50 llamadas sin cargo.
  - **Ajustes por espacio:** la referencia de mercado salió del bloque pauta/medición (quedó en la tabla); el
    cierre "Sin cargo, con informe de resultados incluido." de la prueba se reemplazó por la fila de la tabla;
    prosa de columnas y pasos recortada. El caption del diagrama ya no dice que los mensajes "no se facturan"
    (chocaba con el precio de USD 0,026 por mensaje): ahora solo nombra la ventana de servicio de 24 horas.
  - La línea de fuentes de la hoja 2 agrega "Precios: cotización de Atentina a noviembre de 2026; la campaña de
    Meta Ads se calcula aparte".
  - Todo lo demás se mantiene: entrada neutra, dos vías arriba, diagrama, por qué, cifras, atribución, n ≈ 500.
- **Controles:** `make doc P=riocuarto-propuesta V=3 HOJAS=2` (2 hojas, fuentes de la marca); vistas revisadas a
  110 dpi en las dos hojas: nada cortado ni tapado; `pdftotext` confirma las cifras del presupuesto (ARS 100.000,
  ARS 130.000, USD 0,026, 200-500 por día) y que no queda ninguna mención de "100 llamadas"; contacto igual a
  `site.ts`. Iteraciones de armado: la tabla desplazó la puesta en marcha y la fuentes al pie; se liberaron
  ~40 mm recortando prosa y compactando la tabla, sin tocar las cifras.
