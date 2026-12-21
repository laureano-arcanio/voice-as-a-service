// Prueba de panel.js sin navegador: un DOM mínimo y un fetch falso con varias páginas de fichas.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";

const SOURCE = readFileSync(new URL("../../registros/panel/static/panel.js", import.meta.url), "utf8");

class FakeElement {
  constructor(tag = "div") {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.textContent = "";
    this.value = "";
    this.hidden = false;
    this.dataset = {};
    this.elements = {};
    this.disabled = false;
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = [...nodes]; }
  addEventListener() {}
  querySelector() { return null; }
  querySelectorAll() { return []; }
  setAttribute() {}
}

function harness(personas) {
  const elements = new Map();
  const element = (id, tag = "div") => {
    const node = new FakeElement(tag);
    elements.set(id, node);
    return node;
  };
  const upload = element("upload", "form");
  upload.elements = {
    persona: new FakeElement("select"),
    etiqueta: new FakeElement("input"),
    descripcion: new FakeElement("input"),
    archivo: new FakeElement("input"),
  };
  const filters = element("filters", "form");
  filters.elements = {
    persona: new FakeElement("select"),
    etiqueta: new FakeElement("input"),
  };
  for (const id of ["error", "empty", "list", "upload-error", "upload-ok"]) element(id);

  const personUrls = [];
  const fetch = async (url) => {
    const parsed = new URL(url, "http://registros.test");
    if (parsed.pathname === "/panel/api/persons") {
      personUrls.push(url);
      const page = Number(parsed.searchParams.get("page") || 1);
      const perPage = Number(parsed.searchParams.get("per_page") || 50);
      const start = (page - 1) * perPage;
      return {
        status: 200,
        json: async () => ({
          items: personas.slice(start, start + perPage),
          total: personas.length,
          page,
          per_page: perPage,
        }),
      };
    }
    return { status: 200, json: async () => ({ items: [] }) };
  };

  const context = {
    document: {
      body: { dataset: { page: "" } },
      getElementById: (id) => elements.get(id) || null,
      createElement: (tag) => new FakeElement(tag),
    },
    location: { assign() {}, pathname: "/media" },
    history: { replaceState() {} },
    window: { confirm: () => true },
    fetch,
    URLSearchParams,
    structuredClone,
    setTimeout,
    console,
  };
  vm.createContext(context);
  vm.runInContext(SOURCE, context);
  vm.runInContext("globalThis.mediaPage = new MediaPage();", context);
  return { uploadPersona: upload.elements.persona, filterPersona: filters.elements.persona, personUrls, context };
}

test("los selectores de archivos cargan todas las fichas, no solo las primeras 100", async () => {
  const personas = Array.from({ length: 150 }, (_, i) => ({
    id: `00000000-0000-0000-0000-${String(i).padStart(12, "0")}`,
    name: `Persona ${String(i).padStart(3, "0")}`,
  }));
  const { uploadPersona, filterPersona, personUrls } = harness(personas);
  for (let i = 0; i < 20 && personUrls.length < 2; i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 0));
  }
  await new Promise((resolve) => setTimeout(resolve, 0));

  assert.equal(uploadPersona.children.length, 150);
  assert.equal(filterPersona.children.length, 150);
  assert.equal(uploadPersona.children[149].value, personas[149].id);
  assert.equal(uploadPersona.children[149].textContent, personas[149].name);
  assert.equal(filterPersona.children[120].value, personas[120].id);
  assert.ok(personUrls.some((url) => new URL(url, "http://registros.test").searchParams.get("page") === "2"));
});
