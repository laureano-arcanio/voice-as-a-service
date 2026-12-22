import React from "react";
import { AbsoluteFill } from "remotion";
import { AgenteLogo } from "../../../src/comun/characters";
import { C, F, shadowCard } from "../../../src/comun/theme";
import { Headline, Icon, useIn, usePop } from "../../../src/comun/ui";
import { Anuncio, Baldosa, Paquete, Pie, Rotulo, Traza, recta, useHabla, useT } from "./piezas";
import { AT, en } from "./timeline";

const sube = (p: number, px = 24) => ({ opacity: p, transform: `translateY(${(1 - p) * px}px)` });
const card: React.CSSProperties = { position: "absolute", boxSizing: "border-box", background: "#fff", border: `2px solid ${C.line}`, borderRadius: 24, boxShadow: shadowCard };

const X = 120;
const W = 380;
const Y = 292;
const H = 372;
const CY = Y + 210;
const xs = [X, X + W + 60, X + (W + 60) * 2, X + (W + 60) * 3];
const flecha = (i: number) => recta({ x: xs[i] + W + 6, y: CY }, { x: xs[i + 1] - 10, y: CY });

const Caja: React.FC<{
  i: number; p: number; rotulo: string; rotuloColor?: string; titulo: string; texto: string;
  icono: React.ReactNode; on?: boolean; acento?: boolean;
}> = ({ i, p, rotulo, rotuloColor = C.muted, titulo, texto, icono, on, acento }) => (
  <div style={{
    ...card, left: xs[i], top: Y, width: W, height: H, padding: "26px 28px",
    border: `2px solid ${on ? C.accent : C.line}`, background: acento ? C.accentSoft : "#fff", ...sube(p, 26),
  }}>
    <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 14 }}>
      <Rotulo color={rotuloColor} style={{ fontSize: 18, paddingTop: 8 }}>{rotulo}</Rotulo>
      {icono}
    </div>
    <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 34, lineHeight: 1.12, color: C.ink, letterSpacing: "-0.01em", marginTop: 20 }}>
      {titulo}
    </div>
    <div style={{ fontFamily: F.body, fontSize: 24, lineHeight: 1.34, color: C.ink2, marginTop: 12 }}>
      {texto}
    </div>
  </div>
);

/** 3. Qué es una campaña de Meta: el diagrama del PDF, canales → clic → chat → agente → panel. */
export const Campana: React.FC = () => {
  const t = useT();
  const c1 = useIn(0.3, 0.5);
  const a1 = useIn(en("a4", "hace clic") - 0.15, 0.35);
  const c2 = useIn(en("a4", "se abre solo") - 0.55, 0.5);
  const a2 = useIn(AT.a5 - 0.35, 0.35);
  const c3 = useIn(AT.a5 - 0.2, 0.5);
  const a3 = useIn(en("a5", "cada respuesta") - 0.2, 0.35);
  const c4 = useIn(en("a5", "cada respuesta") - 0.1, 0.5);
  const banda = useIn(en("a5", "cada respuesta") + 0.2, 0.5);
  const chips = ["campaña", "anuncio", "segmento", "barrio", "edad"].map((_, i) => usePop(en("a5", "atribuida") + 0.25 + i * 0.1));
  const talk = useHabla("a5", AT.a5, 0.7);
  const clic = en("a4", "hace clic");
  return (
    <AbsoluteFill>
      <Headline eyebrow="Qué es una campaña de Meta" text="Un anuncio, un clic," accent="y la encuesta en el chat." size={62} />

      <Caja i={0} p={c1} rotulo="El anuncio" titulo="Anuncio de Meta"
        texto="En Facebook e Instagram, segmentado por barrio, edad e intereses."
        icono={<Baldosa size={58}><Anuncio size={32} color="#fff" /></Baldosa>} />
      <Caja i={1} p={c2} rotulo="WhatsApp" rotuloColor={C.wa} on
        titulo="El chat lo inicia el vecino"
        texto="WhatsApp se abre con la conversación ya empezada: opt-in real, sin mensajes masivos."
        icono={<Baldosa size={58} bg="linear-gradient(135deg, #34c07a, #13843f)"><Icon name="wa" size={32} color="#fff" /></Baldosa>} />
      <Caja i={2} p={c3} rotulo="La encuesta" titulo="El agente encuesta" acento on
        texto="Una pregunta por vez, al ritmo del vecino: anónima, en unos dos minutos."
        icono={<div style={{ width: 58, height: 58, borderRadius: 16, background: "#fff", border: `2px solid ${C.line}`, display: "flex", alignItems: "center", justifyContent: "center" }}><AgenteLogo size={46} talk={talk} /></div>} />
      <Caja i={3} p={c4} rotulo="La medición" titulo="Todo queda medido"
        texto="De qué campaña, anuncio y segmento vino cada respuesta, con panel y CSV."
        icono={<Baldosa size={58}><Icon name="chart" size={32} color="#fff" /></Baldosa>} />

      <svg width={1920} height={1080} style={{ position: "absolute", inset: 0 }}>
        <Traza curva={flecha(0)} o={a1} />
        <Traza curva={flecha(1)} o={a2} />
        <Traza curva={flecha(2)} o={a3} />
      </svg>
      <div style={{ position: "absolute", left: xs[0] + W + 8, width: 54, top: CY - 40, textAlign: "center", fontFamily: F.mono, fontSize: 19, color: C.accent, opacity: a1 }}>clic</div>
      <div style={{ position: "absolute", left: xs[1] + W + 8, width: 54, top: CY - 40, textAlign: "center", fontFamily: F.mono, fontSize: 19, color: C.accent, opacity: a2 }}>chat</div>
      <div style={{ position: "absolute", left: xs[2] + W + 8, width: 54, top: CY - 40, textAlign: "center", fontFamily: F.mono, fontSize: 19, color: C.accent, opacity: a3 }}>datos</div>

      <Paquete t={t} curva={flecha(0)} a={clic} b={clic + 0.55}>clic</Paquete>
      <Paquete t={t} curva={flecha(1)} a={AT.a5 - 0.15} b={AT.a5 + 0.35}>chat</Paquete>
      <Paquete t={t} curva={flecha(2)} a={en("a5", "cada respuesta")} b={en("a5", "cada respuesta") + 0.5}>datos</Paquete>

      <div style={{
        position: "absolute", left: 120, right: 120, top: 710, height: 222, boxSizing: "border-box", padding: "28px 40px",
        background: "#fff", border: `2px solid ${C.accent}`, borderRadius: 24, boxShadow: shadowCard, ...sube(banda, 20),
      }}>
        <div style={{ display: "flex", alignItems: "baseline", justifyContent: "space-between", gap: 30 }}>
          <div style={{ fontFamily: F.body, fontSize: 33, lineHeight: 1.25, color: C.ink, maxWidth: 1000 }}>
            Cada respuesta queda atribuida a la <b>campaña</b>, al <b>anuncio</b> y al <b>segmento</b>.
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 10, fontFamily: F.mono, fontSize: 19, color: C.accent2, whiteSpace: "nowrap" }}>
            <Icon name="upload" size={22} color={C.accent} />Panel y CSV
          </div>
        </div>
        <div style={{ display: "flex", gap: 12, marginTop: 22 }}>
          {["campaña", "anuncio", "segmento", "barrio", "edad"].map((x, i) => (
            <div key={x} style={{
              padding: "8px 18px", borderRadius: 999, background: C.accentSoft, border: `2px solid #c9d6fb`, fontFamily: F.mono, fontSize: 20, color: C.accent2,
              transform: `scale(${chips[i]})`, opacity: Math.min(1, chips[i] * 1.5),
            }}>{x}</div>
          ))}
          <div style={{ fontFamily: F.body, fontSize: 21, color: C.ink2, alignSelf: "center", marginLeft: 8, opacity: Math.min(1, chips[4] * 1.2) }}>
            de dónde se hizo cada clic
          </div>
        </div>
      </div>

      <Pie fuente="Diagrama del PDF, en versión video. El vecino inicia el chat: opt-in real." />
    </AbsoluteFill>
  );
};

const CHECKS = [
  { t: "La campaña sale desde la cuenta de anuncios de Meta del municipio.", at: 0.0 },
  { t: "La pauta es a cuenta del municipio y se calcula aparte.", at: 0.0 },
  { t: "La misma cuenta les sirve para las campañas siguientes.", at: 0.0 },
];
const MEDICION = [
  { t: "Atentina configura el agente encuestador y prueba el anuncio, el clic y el chat.", at: 0.0 },
  { t: "Mide cada clic: campaña, anuncio, segmento, barrio y edad.", at: 0.0 },
  { t: "Entrega panel y CSV, con las tasas por canal y por segmento.", at: 0.0 },
];
const PASOS = [
  { t: "Relevamiento", s: "El cuestionario con su equipo y la creativa." },
  { t: "Configuración y pruebas", s: "El agente, el anuncio, el clic y el chat, de punta a punta." },
  { t: "Salida", s: "La campaña con la pauta del municipio y, en paralelo, las 50 llamadas." },
  { t: "Revisión con números", s: "Panel, tasas por canal y por segmento, y cómo seguir." },
];

/** 4. Cómo se implementa: la pauta del municipio, la medición de Atentina y la puesta en marcha. */
export const Implementa: React.FC = () => {
  const izq = useIn(0.3, 0.5);
  const der = useIn(en("a6", "Atentina configura") - 0.4, 0.5);
  const pasos = useIn(en("a6", "mide") - 0.2, 0.5);
  const salida = useIn(en("a6", "Las cincuenta") - 0.2, 0.4);
  const checks = CHECKS.map((c, i) => useIn(0.5 + i * 0.22 + c.at, 0.4));
  const med = MEDICION.map((m, i) => useIn(en("a6", "Atentina configura") + 0.2 + i * 0.35, 0.4));
  return (
    <AbsoluteFill>
      <Headline eyebrow="Cómo se implementa" text="La campaña la lanzan ustedes." accent="La medimos nosotros." size={58} />

      <div style={{ ...card, left: 120, top: 262, width: 820, height: 356, padding: "30px 36px", borderLeft: `10px solid ${C.ok}`, ...sube(izq) }}>
        <Rotulo color={C.ok}>La pauta: del municipio</Rotulo>
        <div style={{ display: "grid", gap: 18, marginTop: 22 }}>
          {CHECKS.map((c, i) => (
            <div key={c.t} style={{ display: "flex", alignItems: "flex-start", gap: 14, fontFamily: F.body, fontSize: 26, lineHeight: 1.28, color: C.ink, ...sube(checks[i], 12) }}>
              <Icon name="check" size={28} color={C.ok} />{c.t}
            </div>
          ))}
        </div>
      </div>

      <div style={{ ...card, left: 980, top: 262, width: 820, height: 356, padding: "30px 36px", borderLeft: `10px solid ${C.accent}`, ...sube(der) }}>
        <Rotulo>La medición: Atentina</Rotulo>
        <div style={{ display: "grid", gap: 18, marginTop: 22 }}>
          {MEDICION.map((m, i) => (
            <div key={m.t} style={{ display: "flex", alignItems: "flex-start", gap: 14, fontFamily: F.body, fontSize: 26, lineHeight: 1.28, color: C.ink, ...sube(med[i], 12) }}>
              <Icon name="check" size={28} color={C.accent} />{m.t}
            </div>
          ))}
        </div>
      </div>

      <div style={{ position: "absolute", left: 120, right: 120, top: 652, opacity: pasos }}>
        <Rotulo color={C.muted}>Puesta en marcha</Rotulo>
      </div>
      <div style={{ position: "absolute", left: 120, right: 120, top: 692, display: "flex", gap: 20 }}>
        {PASOS.map((p, i) => (
          <div key={p.t} style={{
            flex: 1, height: 220, boxSizing: "border-box", padding: "24px 26px", background: "#fff", border: `2px solid ${i === 2 && salida > 0.4 ? C.accent : C.line}`,
            borderRadius: 22, boxShadow: shadowCard, ...sube(pasos, 20),
          }}>
            <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
              <div style={{ width: 46, height: 46, borderRadius: 23, background: C.accent, color: "#fff", display: "flex", alignItems: "center", justifyContent: "center", fontFamily: F.display, fontWeight: 800, fontSize: 26 }}>{i + 1}</div>
              <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 28, lineHeight: 1.1, color: C.ink }}>{p.t}</div>
            </div>
            <div style={{ fontFamily: F.body, fontSize: 22, lineHeight: 1.3, color: C.ink2, marginTop: 14 }}>{p.s}</div>
            {i === 2 ? (
              <div style={{ marginTop: 10, display: "flex", alignItems: "center", gap: 8, fontFamily: F.mono, fontSize: 18, color: C.accent, opacity: salida }}>
                <Icon name="phone" size={20} color={C.accent} />50 llamadas en paralelo
              </div>
            ) : null}
          </div>
        ))}
      </div>

      <Pie fuente="La pauta de Meta se calcula aparte; las 50 llamadas sin cargo son una oferta de Atentina." />
    </AbsoluteFill>
  );
};
