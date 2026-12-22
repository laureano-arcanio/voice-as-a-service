import React from "react";
import { AbsoluteFill } from "remotion";
import { Montaje } from "../../../src/comun/montaje";
import { Cierre, Intro, Porque, Recorrido, Requisitos, Vencimientos } from "./placas";
import {
  Atras, Centro, Contacto, Correo, Detalles, Direccion, Documentos, Donde, Empezar, Enviado, Metodos, NoLlega, Pais,
  Razon, Registro, Revision, Telefono,
} from "./escenas";
import { DUR, INTRO_FADE, SCENES, VOICES } from "./timeline";

const DIR = "proyectos/meta-verificacion-empresa";

/** Verificación de la empresa en Meta: tutorial con capturas reales, 23 escenas. */
export const MetaVerificacionEmpresaVideo: React.FC = () => (
  <AbsoluteFill style={{ background: "#fff" }}>
    <Montaje
      dir={DIR}
      escenas={SCENES}
      voces={VOICES}
      duraciones={DUR}
      intro="intro"
      introFade={INTRO_FADE}
      componentes={{
        intro: Intro,
        porque: Porque,
        requisitos: Requisitos,
        recorrido: Recorrido,
        donde: Donde,
        centro: Centro,
        empezar: Empezar,
        pais: Pais,
        razon: Razon,
        direccion: Direccion,
        contacto: Contacto,
        registro: Registro,
        detalles: Detalles,
        telefono: Telefono,
        "no-llega": NoLlega,
        atras: Atras,
        metodos: Metodos,
        documentos: Documentos,
        correo: Correo,
        vencimientos: Vencimientos,
        enviado: Enviado,
        revision: Revision,
        cierre: Cierre,
      }}
    />
  </AbsoluteFill>
);
