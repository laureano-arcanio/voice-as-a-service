import dur from "../../../public/proyectos/meta-verificacion-empresa/vo/duraciones.json";
import { armarEscenas, duracionTotal, Voz } from "../../../src/comun/montaje";

export const DUR: Record<string, number> = dur;

// Escenas (s). La intro se funde 0,6 s con la siguiente. Las duraciones salen de los WAV de la locución más aire.
export const INTRO_FADE = 0.6;
const LENS = {
  intro: 12.0,
  porque: 12.0,
  requisitos: 14.5,
  recorrido: 11.0,
  donde: 10.0,
  centro: 8.1,
  empezar: 8.0,
  pais: 10.2,
  razon: 9.5,
  direccion: 6.8,
  contacto: 10.0,
  registro: 8.0,
  detalles: 7.0,
  telefono: 5.2,
  "no-llega": 5.2,
  atras: 8.5,
  metodos: 10.0,
  documentos: 11.0,
  correo: 8.5,
  vencimientos: 11.5,
  enviado: 7.7,
  revision: 11.0,
  cierre: 10.2,
};
export type SceneId = keyof typeof LENS;
export const SCENES = armarEscenas<SceneId>(LENS, "intro", INTRO_FADE);
export const TOTAL = duracionTotal(SCENES);

// Cuándo arranca cada voz dentro de su escena (s)
export const AT = {
  v01: 0.9, v02: 0.5, v03: 0.5, v04: 0.5, v05: 0.7, v06: 0.7, v07: 0.7, v08: 0.7, v09: 0.7, v10: 0.7, v11: 0.7,
  v12: 0.7, v13: 0.7, v14: 0.6, v15: 0.6, v16: 0.7, v17: 0.7, v18: 0.7, v19: 0.7, v20: 0.5, v21: 0.7, v22: 0.7, v23: 0.8,
} as const;
export type VoId = keyof typeof AT;

export const ESCENA_DE: Record<VoId, SceneId> = {
  v01: "intro", v02: "porque", v03: "requisitos", v04: "recorrido", v05: "donde", v06: "centro", v07: "empezar",
  v08: "pais", v09: "razon", v10: "direccion", v11: "contacto", v12: "registro", v13: "detalles", v14: "telefono",
  v15: "no-llega", v16: "atras", v17: "metodos", v18: "documentos", v19: "correo", v20: "vencimientos",
  v21: "enviado", v22: "revision", v23: "cierre",
};

export const VOICES: Voz[] = (Object.keys(AT) as VoId[]).map((id) => ({ id, scene: ESCENA_DE[id], at: AT[id] }));
