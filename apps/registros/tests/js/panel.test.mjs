// Prueba de la paginación de fichas de los selectores de archivos, sin DOM.
import test from "node:test";
import assert from "node:assert/strict";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const { PERSONS_PER_PAGE, loadAllPersons, nextPersonsPage } =
  require("../../registros/panel/static/pagination.js");

function responseFor(persons, page, perPage = PERSONS_PER_PAGE) {
  const start = (page - 1) * perPage;
  return {
    status: 200,
    data: { items: persons.slice(start, start + perPage), total: persons.length, page, per_page: perPage },
  };
}

test("los selectores de archivos cargan todas las fichas, no solo las primeras 100", async () => {
  const persons = Array.from({ length: 150 }, (_, i) => ({
    id: `00000000-0000-0000-0000-${String(i).padStart(12, "0")}`,
    name: `Persona ${String(i).padStart(3, "0")}`,
  }));
  const requested = [];
  const loaded = [];
  await loadAllPersons(async (page) => {
    requested.push(page);
    return responseFor(persons, page);
  }, (item) => loaded.push(item));

  assert.equal(PERSONS_PER_PAGE, 100);
  assert.deepEqual(requested, [1, 2]);
  assert.deepEqual(loaded, persons);
});

test("la paginación corta en el total justo y con una página vacía", async () => {
  const exact = Array.from({ length: 200 }, (_, i) => ({ id: String(i) }));
  const requested = [];
  await loadAllPersons(async (page) => {
    requested.push(page);
    return responseFor(exact, page);
  }, () => {});
  assert.deepEqual(requested, [1, 2]);

  const emptyTotal = [];
  assert.equal(nextPersonsPage(1, { items: [], total: 500, per_page: 100 }), null);
  assert.equal(nextPersonsPage(1, { items: [{ id: "1" }], total: 150, per_page: 0 }), null);
  assert.equal(nextPersonsPage(1, { items: [{ id: "1" }], total: 150 }), null);
  assert.equal(nextPersonsPage(1, { items: [{ id: "1" }], total: 150, per_page: 100 }), 2);
  assert.deepEqual(emptyTotal, []);
});

test("si la API falla, no se piden más páginas", async () => {
  const requested = [];
  await loadAllPersons(async (page) => {
    requested.push(page);
    return page === 1
      ? { status: 200, data: { items: [{ id: "1" }], total: 500, page, per_page: 100 } }
      : { status: 500, data: null };
  }, () => {});
  assert.deepEqual(requested, [1, 2]);
});
