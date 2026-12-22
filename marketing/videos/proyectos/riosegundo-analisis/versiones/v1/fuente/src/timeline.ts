import dur from "../../../public/proyectos/riosegundo-analisis/vo/duraciones.json";
import guion from "../guion.json";
import { armarEscenas, duracionTotal, type Voz } from "../../../src/comun/montaje";

// Escenas (s), en el orden del PDF riocuarto-propuesta v4 (el cliente es la Municipalidad de Río Segundo).
// La intro se funde con la siguiente (INTRO_FADE s) y espera 2 s con la portada antes de la voz.
export const INTRO_FADE = 0.6;
const LENS = { intro: 9.0, vias: 11.9, campana: 13.45, implementa: 12.2, costos: 18.0, resultado: 22.45, conclusion: 10.6, cierre: 4.1 };
export type SceneId = keyof typeof LENS;
export const SCENES = armarEscenas(LENS, "intro", INTRO_FADE);
export const TOTAL = duracionTotal(SCENES);
export const CIERRE_LEN = LENS.cierre;

type Id = keyof typeof dur;
const GAP = 0.35;

// Momento en que arranca cada voz, relativo a su escena (s).
const a1 = 2.0;
const a2 = 0.4;
const a3 = a2 + dur.a2 + GAP;
const a4 = 0.4;
const a5 = a4 + dur.a4 + GAP;
const a6 = 0.4;
const a7 = 0.4;
const a8 = a7 + dur.a7 + GAP;
const a9 = 0.4;
const a10 = a9 + dur.a9 + GAP;
const a11 = a10 + dur.a10 + GAP;
const a12 = 0.4;
const a13 = 0.5;
export const AT: Record<Id, number> = { a1, a2, a3, a4, a5, a6, a7, a8, a9, a10, a11, a12, a13 };

const TEXTO = Object.fromEntries(guion.lineas.map((l) => [l.id, l.texto])) as Record<Id, string>;

/** Momento aproximado (s, relativo a la escena) en que la voz `id` dice `frag`: proporcional a los caracteres. */
export const en = (id: Id, frag: string) => {
  const t = TEXTO[id];
  const i = t.indexOf(frag);
  if (i < 0) throw new Error(`"${frag}" no está en ${id}`);
  return AT[id] + (dur[id] * i) / t.length;
};

export const VOICES: Voz[] = [
  { id: "a1", scene: "intro", at: AT.a1 },
  { id: "a2", scene: "vias", at: AT.a2 },
  { id: "a3", scene: "vias", at: AT.a3 },
  { id: "a4", scene: "campana", at: AT.a4 },
  { id: "a5", scene: "campana", at: AT.a5 },
  { id: "a6", scene: "implementa", at: AT.a6 },
  { id: "a7", scene: "costos", at: AT.a7 },
  { id: "a8", scene: "costos", at: AT.a8 },
  { id: "a9", scene: "resultado", at: AT.a9 },
  { id: "a10", scene: "resultado", at: AT.a10 },
  { id: "a11", scene: "resultado", at: AT.a11 },
  { id: "a12", scene: "conclusion", at: AT.a12 },
  { id: "a13", scene: "cierre", at: AT.a13 },
];
export const DUR = dur;
