import React from "react";
import { AbsoluteFill } from "remotion";
import { C, F } from "../../../src/comun/theme";
import { useIn } from "../../../src/comun/ui";
import { Etiqueta, Leyenda, Nota, Titulo, Tomas } from "./pantalla";

/**
 * Las 17 escenas con capturas del recorrido. Cada una: las tomas (imagen, cámara, atenuado y aros), el título
 * arriba a la izquierda y, si agrega algo, una bajada al pie.
 */

const P = 1199; // alto de 02–16
const M = 820; // alto de 17–23
const C7 = 764; // alto de 24–26
const ANCHO = 1794;

/** 5 · Dónde está el estado: Configuración → Información del negocio.
 * El encuadre deja la columna de rótulos entera (la cámara no pasa del gutter de la izquierda) y el velo es más
 * claro: la fila del estado y su contexto tienen que leerse sin esfuerzo. */
export const Donde: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "02-ajustes-informacion-negocio.png", iw: ANCHO, ih: P, sombra: true,
      cam: [[0, 0.84, 0.5, 0.5], [1.7, 1.30, 0.592, 0.455]],
      foco: [384, 566, 1752, 672], focoAt: 1.9, atenuar: 0.45,
      aros: [{ r: [1592, 590, 1734, 640], a: 2.6, b: 9.4 }],
    }]} />
    <Titulo eyebrow="Paso 1 de 5 · Entrar" texto="Configuración →" acento="Información del negocio." />
    <Etiqueta left={700} top={451} pico="abajo" picoX={210} at={2.4}>Ver detalles → <b>estado de verificación</b></Etiqueta>
  </AbsoluteFill>
);

/** 6 · El Centro de seguridad y el caso de uso. */
export const Centro: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "03-centro-seguridad-verificacion.png", iw: ANCHO, ih: P, sombra: true,
      cam: [[0, 1.1, 0.5, 0.5], [1.5, 1.75, 0.45, 0.6]],
      foco: [566, 610, 1062, 926], focoAt: 1.0,
      aros: [{ r: [886, 856, 1022, 908], a: 2.3, b: 7.6 }],
    }]} />
    <Titulo eyebrow="Paso 1 de 5" texto="Centro de seguridad," acento="Iniciar verificación." />
    <Nota at={1.9}>Verificación de la empresa · caso de uso: cómo crear una cuenta de WhatsApp Business</Nota>
  </AbsoluteFill>
);

/** 7 · Los tres pasos del modal. */
export const Empezar: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "04-verifica-tu-empresa.png", iw: ANCHO, ih: P,
      cam: [[0, 0.94, 0.45, 0.5], [1.3, 0.98, 0.45, 0.5]],
      aros: [{ r: [978, 920, 1140, 972], a: 2.0, b: 7.6 }],
    }]} />
    <Titulo eyebrow="Paso 1 de 5" texto="Tres pasos:" acento="datos, conexión y documentos." />
    <Leyenda items={[{ texto: "1 · Datos de la empresa", at: 2.2 }, { texto: "2 · Cómo confirmar la conexión", at: 3.6 }, { texto: "3 · Sube documentos", at: 5.0 }]} left={1386} top={430} />
  </AbsoluteFill>
);

/** 8 · País, tipo de empresa y registro oficial. */
export const Pais: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      { t: 0, img: "05-selecciona-pais.png", iw: ANCHO, ih: P, cam: [[0, 1.5, 0.473, 0.44]], foco: [620, 336, 1160, 526], focoAt: 0.5 },
      { t: 3.4, img: "06-tipo-de-empresa.png", iw: ANCHO, ih: P, cam: [[0, 1.2, 0.45, 0.5]], foco: [620, 320, 1160, 600], focoAt: 0.4, aros: [{ r: [628, 480, 1152, 578], a: 0.7, b: 3.4 }] },
      { t: 6.8, img: "07-empresa-registrada.png", iw: ANCHO, ih: P, cam: [[0, 1.45, 0.473, 0.44]], foco: [620, 348, 1160, 620], focoAt: 0.4, aros: [{ r: [628, 430, 1152, 502], a: 0.6, b: 3.2 }] },
    ]} />
    <Titulo eyebrow="Paso 2 de 5 · Tus datos" texto="País, tipo de empresa" acento="y registro." />
    <Leyenda items={[{ texto: "Argentina", at: 0.9 }, { texto: "Sociedad unipersonal", at: 4.3 }, { texto: "Registrada", at: 7.7 }]} left={1490} top={400} />
  </AbsoluteFill>
);

/** 9 · Razón social y nombre alternativo, reescritos con datos de fantasía. */
export const Razon: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "08-nombre-empresa.png", iw: ANCHO, ih: P,
      cam: [[0, 1.2, 0.45, 0.5], [1.4, 1.25, 0.45, 0.5]],
      foco: [620, 438, 1160, 706], focoAt: 0.6,
      aros: [{ r: [640, 492, 1092, 558], a: 1.6, b: 4.8 }, { r: [640, 586, 1092, 652], a: 5.0, b: 9.2 }],
    }]} />
    <Titulo eyebrow="Paso 2 de 5" texto="La razón social," acento="letra por letra." />
    <Nota at={1.8}>Como en el documento, sin abreviar</Nota>
  </AbsoluteFill>
);

/** 10 · La dirección, cinco campos. */
export const Direccion: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "09-direccion.png", iw: ANCHO, ih: P,
      cam: [[0, 1.3, 0.45, 0.53], [5.4, 1.35, 0.45, 0.54]],
      foco: [620, 490, 1160, 800], focoAt: 0.6,
      aros: [
        { r: [642, 510, 1152, 568], a: 0.9, b: 2.0 },
        { r: [642, 582, 1152, 636], a: 2.0, b: 3.0 },
        { r: [642, 654, 1152, 708], a: 3.0, b: 4.0 },
        { r: [642, 722, 1152, 778], a: 4.0, b: 5.2 },
      ],
    }]} />
    <Titulo eyebrow="Paso 2 de 5" texto="La dirección," acento="como en el documento." />
    <Nota at={1.2}>Calle y número, localidad, provincia y código postal</Nota>
  </AbsoluteFill>
);

/** 11 · Teléfono, sitio y el reCAPTCHA. */
export const Contacto: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      {
        t: 0, img: "10-telefono-y-sitio.png", iw: ANCHO, ih: P, cam: [[0, 1.45, 0.45, 0.45]], foco: [620, 448, 1160, 672], focoAt: 0.5,
        aros: [{ r: [728, 488, 1160, 552], a: 0.8, b: 3.4 }, { r: [642, 586, 1156, 646], a: 3.8, b: 6.6 }],
      },
      {
        t: 7.0, img: "11-confirmar-identidad.png", iw: ANCHO, ih: P, cam: [[0, 1.2, 0.45, 0.5]], foco: [615, 280, 1165, 930], focoAt: 0.4,
        aros: [{ r: [620, 338, 944, 432], a: 0.5, b: 3.0 }],
      },
    ]} />
    <Titulo eyebrow="Paso 2 de 5" texto="Un teléfono que reciba códigos" acento="y el sitio de la empresa." />
    <Nota at={1.0}>El sitio, con https · y el tilde de “no soy un robot”</Nota>
  </AbsoluteFill>
);

/** 12 · Los registros públicos: el titular, difuminado. */
export const Registro: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "12-selecciona-tu-empresa.png", iw: ANCHO, ih: P,
      cam: [[0, 1.05, 0.45, 0.5], [1.4, 1.15, 0.45, 0.5]],
      foco: [618, 258, 1172, 726], focoAt: 0.8,
      aros: [{ r: [1127, 649, 1145, 668], a: 2.4, b: 7.4 }],
    }]} />
    <Titulo eyebrow="Paso 3 de 5 · El registro" texto="Meta busca en los" acento="registros públicos." />
    <Nota at={2.2}>6 resultados · elegís el que coincide por domicilio y CUIT</Nota>
  </AbsoluteFill>
);

/** 13 · El teléfono lo pone el registro y no se edita. */
export const Detalles: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "13-revisa-los-detalles.png", iw: ANCHO, ih: P,
      cam: [[0, 1.35, 0.45, 0.47], [1.2, 1.4, 0.45, 0.47]],
      foco: [622, 400, 1165, 700], focoAt: 1.5,
      aros: [{ r: [636, 580, 1152, 626], a: 2.0, b: 6.6 }],
    }]} />
    <Titulo eyebrow="Paso 3 de 5" texto="El teléfono lo pone" acento="el registro." />
    <Etiqueta left={450} top={560} pico="derecha" picoY={24} at={2.2}>No se edita</Etiqueta>
  </AbsoluteFill>
);

/** 14 · El código va al número del registro, no al que cargaste. */
export const Telefono: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      {
        t: 0, img: "14-como-confirmar-conexion.png", iw: ANCHO, ih: P, cam: [[0, 1.3, 0.45, 0.47]],
        foco: [615, 268, 1165, 582], focoAt: 0.4,
        aros: [{ r: [620, 447, 1152, 646], a: 0.8, b: 3.4 }],
      },
      {
        t: 3.5, img: "15-confirma-tu-numero.png", iw: ANCHO, ih: P, cam: [[0, 1.5, 0.45, 0.44]], foco: [612, 300, 1165, 660], focoAt: 0.3,
        aros: [{ r: [728, 450, 1060, 512], a: 0.4, b: 1.7 }],
      },
    ]} />
    <Titulo eyebrow="Paso 3 de 5" texto="El código va" acento="a ese número." />
    <Nota at={1.2} tone="warn">Al número del registro, no al que cargaste vos</Nota>
  </AbsoluteFill>
);

/** 15 · Si el teléfono está dado de baja, el código no llega. */
export const NoLlega: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "16-codigo-de-confirmacion.png", iw: ANCHO, ih: P,
      cam: [[0, 1.45, 0.45, 0.44]],
      foco: [622, 340, 1160, 500], focoAt: 0.8,
      cruz: { r: [908, 396, 1040, 432], at: 1.0 },
    }]} />
    <Titulo eyebrow="Paso 3 de 5" texto="Si está dado de baja," acento="el código no llega." />
    <Nota at={1.4} tone="warn">No insistas: volvé atrás y elegí otro camino</Nota>
  </AbsoluteFill>
);

/** 16 · Volver atrás y elegir “Mi empresa no figura en la lista”.
 * Sin la 17 (la opción de verificación de identidad sale elegida y destaca el método que el video no recomienda):
 * la vuelta atrás se cuenta con la 13, el botón Atrás rotulado, y después la 18 con la opción elegida. */
export const Atras: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      {
        t: 0, img: "13-revisa-los-detalles.png", iw: ANCHO, ih: P,
        cam: [[0, 1.43, 0.47, 0.48], [3.5, 1.46, 0.47, 0.485]], foco: [608, 306, 1170, 852], focoAt: 0.4,
        aros: [{ r: [880, 768, 968, 818], a: 0.6, b: 3.2 }],
      },
      {
        t: 3.6, img: "18-mi-empresa-no-figura.png", iw: ANCHO, ih: M,
        cam: [[0, 1.36, 0.40, 0.634], [4.9, 1.44, 0.40, 0.634]], foco: [600, 634, 1170, 766], focoAt: 0.4,
        aros: [{ r: [614, 642, 1162, 700], a: 0.5, b: 4.8 }, { r: [978, 716, 1148, 766], a: 3.0, b: 4.8 }],
      },
    ]} />
    <Titulo eyebrow="Paso 3 de 5" texto="“Mi empresa" acento="no figura en la lista”." />
    <Etiqueta left={716} top={850} pico="derecha" picoY={26} at={0.8} out={3.2}>Volver atrás</Etiqueta>
    <Nota at={3.8}>Se verifica con documentos, sin el teléfono del registro</Nota>
  </AbsoluteFill>
);

/** 17 · Los métodos sin registro: el correo es el recomendado. */
export const Metodos: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "19-metodos-sin-registro.png", iw: ANCHO, ih: M,
      cam: [[0, 0.87, 0.45, 0.5]],
      foco: [620, 228, 1170, 330], focoAt: 0.7,
      aros: [{ r: [616, 231, 1162, 325], a: 0.8, b: 6.2 }],
    }]} />
    <Titulo eyebrow="Paso 3 de 5" texto="Correo electrónico:" acento="el recomendado." />
    <Nota at={2.0}>Los otros métodos usan el número del registro</Nota>
  </AbsoluteFill>
);

/** 18 · El documento fiscal vigente y la pregunta de la dirección. */
export const Documentos: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      {
        t: 0, img: "20-subir-documentos.png", iw: ANCHO, ih: M, cam: [[0, 1.0, 0.45, 0.5]], foco: [615, 276, 1167, 576], focoAt: 0.4,
        aros: [{ r: [628, 424, 1152, 492], a: 0.6, b: 2.6 }, { r: [628, 492, 1152, 548], a: 2.6, b: 5.0 }],
      },
      {
        t: 5.2, img: "21-documento-subido.png", iw: ANCHO, ih: M, cam: [[0, 0.87, 0.45, 0.5]], foco: [615, 216, 1167, 566], focoAt: 0.3,
        aros: [{ r: [628, 238, 1160, 302], a: 0.4, b: 2.4 }, { r: [630, 461, 1152, 506], a: 2.4, b: 4.2 }],
      },
    ]} />
    <Titulo eyebrow="Paso 4 de 5 · Documentos y correo" texto="Documento fiscal," acento="vigente y a nombre de la empresa." />
    <Nota at={1.2}>Lo más fuerte: la constancia de inscripción de ARCA</Nota>
  </AbsoluteFill>
);

/** 19 · El correo del dominio y el código de seis dígitos. */
export const Correo: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      {
        t: 0, img: "22-confirma-correo.png", iw: ANCHO, ih: M, cam: [[0, 1.0, 0.45, 0.5]], foco: [615, 268, 1167, 512], focoAt: 0.4,
        aros: [{ r: [636, 356, 1152, 412], a: 0.6, b: 2.4 }, { r: [860, 438, 1152, 486], a: 2.4, b: 4.2 }],
      },
      {
        t: 4.3, img: "23-codigo-por-correo.png", iw: ANCHO, ih: M, cam: [[0, 1.0, 0.45, 0.5]], foco: [615, 168, 1167, 372], focoAt: 0.3,
        aros: [{ r: [624, 310, 844, 330], a: 0.5, b: 3.8 }],
      },
    ]} />
    <Titulo eyebrow="Paso 4 de 5" texto="Un código de seis dígitos" acento="al correo de la empresa." />
    <Nota at={1.4}>El código no se comparte ni se dicta · vence a los 60 minutos</Nota>
  </AbsoluteFill>
);

/** 21 · Información enviada. */
export const Enviado: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[
      {
        t: 0, img: "24-codigo-ingresado.png", iw: ANCHO, ih: C7, cam: [[0, 1.0, 0.45, 0.5]], foco: [615, 160, 1167, 300], focoAt: 0.4,
        aros: [{ r: [636, 204, 1152, 272], a: 0.6, b: 3.0 }],
      },
      {
        t: 3.2, img: "25-informacion-enviada.png", iw: ANCHO, ih: C7, cam: [[0, 1.0, 0.45, 0.5]], foco: [615, 230, 1167, 420], focoAt: 0.3,
      },
    ]} />
    <Titulo eyebrow="Paso 5 de 5 · La revisión" texto="Información" acento="enviada." />
    <Nota at={3.6}>Dos días hábiles en pantalla · hasta catorce según Meta</Nota>
  </AbsoluteFill>
);

/** 22 · El estado queda en revisión: zoom al bloque de verificación, con la fila del estado limpia.
 * El velo baja a 0,4 porque acá el dato (En revisión) es el remate y tiene que leerse de un vistazo. */
export const Revision: React.FC = () => (
  <AbsoluteFill>
    <Tomas tomas={[{
      t: 0, img: "26-verificacion-en-revision.png", iw: ANCHO, ih: C7, sombra: true,
      cam: [[0, 0.95, 0.45, 0.55], [3.0, 1.88, 0.393, 0.565]],
      foco: [546, 242, 1042, 536], focoAt: 1.9, atenuar: 0.4,
      aros: [{ r: [578, 478, 736, 514], a: 2.4, b: 10.4 }],
    }]} />
    <Titulo eyebrow="Paso 5 de 5" texto="Estado:" acento="en revisión." ancho={440} />
    <Nota at={2.2}>Cuando responda: correo y Centro de seguridad · si rechaza, el motivo</Nota>
  </AbsoluteFill>
);

/** Píldora de estado, para el cierre y la revisión. */
export const EnRevision: React.FC = () => {
  const p = useIn(0.3, 0.5);
  return (
    <div style={{
      position: "absolute", left: 100, top: 100, display: "inline-flex", alignItems: "center", gap: 12, background: C.accentSoft,
      color: C.accent2, border: `2px solid #cfdcff`, borderRadius: 999, padding: "12px 26px", opacity: p,
      fontFamily: F.mono, fontSize: 24, letterSpacing: "0.06em", textTransform: "lowercase",
    }}>
      en revisión
    </div>
  );
};
