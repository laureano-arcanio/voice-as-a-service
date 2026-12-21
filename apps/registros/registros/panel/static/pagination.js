// Paginación de /panel/api/persons para los selectores de archivos. Sin DOM: se prueba con Node.
"use strict";

const PERSONS_PER_PAGE = 100;

// Página siguiente, o null si ya está el total o la API vino vacía o sin `per_page`.
function nextPersonsPage(page, data) {
  const items = (data && data.items) || [];
  const total = (data && data.total) || 0;
  const perPage = (data && data.per_page) || 0;
  if (perPage <= 0 || items.length === 0 || page * perPage >= total) return null;
  return page + 1;
}

// Recorre todas las páginas de fichas y entrega cada una a `onItem`.
async function loadAllPersons(fetchPage, onItem) {
  let page = 1;
  while (page !== null) {
    const result = await fetchPage(page);
    if (result.status !== 200) return;
    for (const item of result.data.items) onItem(item);
    page = nextPersonsPage(page, result.data);
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { PERSONS_PER_PAGE, loadAllPersons, nextPersonsPage };
}
