# riocuarto-propuesta · v4

Estado: borrador

- **Pedidos anteriores:** v1 y correcciones en el README del proyecto y [NOTAS de la v1](../v1/NOTAS.md); v2 en
  [NOTAS de la v2](../v2/NOTAS.md); v3 en [NOTAS de la v3](../v3/NOTAS.md).
- **Corrección (24-nov-2026, Laureano):** el destinatario real es la **Municipalidad de Río Segundo (Córdoba)**, no
  la de Río Cuarto. Todo lo demás de la v3 se mantiene igual (sin destinatario personal, sin datos oficiales del
  municipio, presupuesto, 2 páginas).
- **Archivos:** `documento.html` (fuente, copiada de la v3 y editada), `documento.pdf` (2 hojas A4, fuentes de la
  marca incrustadas), `vista-1.png` y `vista-2.png`.
- **Qué cambió de la v3 (solo el nombre del cliente):**
  - `<title>`: "Atentina · Propuesta para la Municipalidad de Río Segundo".
  - Los dos bloques de cabecera: "PROPUESTA · MUNICIPALIDAD DE RÍO SEGUNDO / NOVIEMBRE 2026".
  - El pie de página de la hoja 1: "Atentina · Municipalidad de Río Segundo".
  - El texto de la hoja 2: "apuntada a los vecinos de Río Segundo".
  - Nada más: la carpeta del proyecto sigue `riocuarto-propuesta` (nombre inicial con error; historial de git y
    de versiones v1-v3 intacto) y la base de conocimiento pasa a `comercial/demos/riosegundo.md` (en armado
    paralelo; el README la referencia por path).
- **Controles:** `make doc P=riocuarto-propuesta V=4 HOJAS=2` (2 hojas A4 exactas, fuentes de la marca
  incrustadas; `pdffonts` solo Bricolage, Figtree e IBM Plex Mono). `pdftotext`: **cero** ocurrencias de
  "cuarto" (insensible a mayúsculas), 4 de "Río Segundo", y sin menciones de Roger, Fabre, población, seguidores
  u otros datos oficiales (el único match de "estadística" es "no estadística", de la nota del piloto). Contacto
  como texto (0800-220-1233, atentina.com.ar, hola@atentina.com.ar, WhatsApp). Vistas a 110 dpi revisadas: nada
  cortado ni tapado; contenido idéntico a la v3 en todo lo demás.
