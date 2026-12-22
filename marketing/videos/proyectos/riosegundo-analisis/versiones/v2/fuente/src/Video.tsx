import React from "react";
import dur from "../../../public/proyectos/riosegundo-analisis/vo/duraciones.json";
import { Montaje } from "../../../src/comun/montaje";
import { Campana, Implementa } from "./campana";
import { Conclusion, Resultado } from "./resultado";
import { Cierre, Intro, Vias } from "./escenas";
import { Costos } from "./costos";
import { INTRO_FADE, SCENES, VOICES } from "./timeline";

/** Municipalidad de Río Segundo: la propuesta de encuestas ciudadanas, con el formato del PDF. */
export const RiosegundoAnalisisVideo: React.FC = () => (
  <Montaje
    dir="proyectos/riosegundo-analisis"
    escenas={SCENES}
    componentes={{ intro: Intro, vias: Vias, campana: Campana, implementa: Implementa, costos: Costos, resultado: Resultado, conclusion: Conclusion, cierre: Cierre }}
    voces={VOICES}
    duraciones={dur}
    intro="intro"
    introFade={INTRO_FADE}
  />
);
