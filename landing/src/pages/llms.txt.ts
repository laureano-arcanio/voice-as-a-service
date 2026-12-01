// /llms.txt (llmstxt.org): resumen del sitio para asistentes de IA, generado en el build con los datos de la landing.
import type { APIRoute } from "astro";
import { channels } from "../data/channels";
import { industries } from "../data/industries";
import { SITE } from "../data/schema";
import { capabilities, contactEmail, contactPhone, freePlan, plans, verticals, voiceCount, voiceCountFemale, voiceCountMale } from "../data/site";

const url = (path: string) => `${SITE}${path}`;
const strip = (t: string) => t.replace(/<[^>]+>/g, "");
const link = (title: string, path: string, desc: string) => `- [${title}](${url(path)}): ${desc}`;

export const GET: APIRoute = () => {
  const lines = [
    "# Atentina",
    "",
    `> Agentes de voz con inteligencia artificial que atienden llamadas telefónicas, WhatsApp y llamadas web, con inferencia propia (LLM, transcripción y síntesis de voz) en servidores en Argentina, ${voiceCount} voces con acento argentino y precios en pesos por mes.`,
    "",
    "## Voces argentinas y texto a voz",
    "",
    `${voiceCount} voces con acento argentino (${voiceCountFemale} femeninas y ${voiceCountMale} masculinas), por API compatible con OpenAI, en el panel (Texto a voz) y en los agentes.`,
    "",
    ...capabilities.filter((c) => c.slug === "voces-argentinas" || c.slug === "transcripcion").map((c) => link(c.title, `/plataforma/${c.slug}`, c.summary)),
    "",
    "## Planes y precios",
    "",
    ...[freePlan, ...plans].map((p) => link(p.name, "/#precios", `${p.price}${p.per ? ` ${p.per}` : ""}. ${p.for} ${strip(p.items.find((i) => i.includes("minutos")) ?? "")}`.trim())),
    "",
    "## Plataforma y canales",
    "",
    ...capabilities.filter((c) => c.slug !== "voces-argentinas" && c.slug !== "transcripcion").map((c) => link(c.title, `/plataforma/${c.slug}`, c.summary)),
    ...channels.map((c) => link(c.name, `/canales/${c.slug}`, c.short)),
    "",
    "## Casos de uso",
    "",
    ...verticals.map((v) => link(v.title, `/casos-de-uso/${v.slug}`, v.metaDescription)),
    ...industries.filter((i) => i.group === "industria").map((i) => link(i.name, `/casos-de-uso/${i.slug}`, i.short)),
    "",
    "## Para desarrolladores",
    "",
    link("Desarrolladores", "/desarrolladores", "API de inferencia compatible con OpenAI (LLM, transcripción y síntesis) y agentes por API."),
    link("Documentación de la API", "/desarrolladores/docs/api", "Endpoints, autenticación, alcances y límites."),
    link("Documentación del MCP", "/desarrolladores/docs/mcp", "Servidor MCP para manejar la plataforma desde un asistente de IA."),
    "",
    "## Contacto",
    "",
    `- Teléfono (atiende un agente): ${contactPhone.display}`,
    `- Email: ${contactEmail}`,
    `- Registro gratis: ${url("/registro")}`,
    "",
  ];
  return new Response(lines.join("\n"), { headers: { "Content-Type": "text/plain; charset=utf-8" } });
};
