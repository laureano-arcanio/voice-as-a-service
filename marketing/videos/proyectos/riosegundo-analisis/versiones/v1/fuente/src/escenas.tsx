import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile } from "remotion";
import { C, CLAMP, F, shadowCard } from "../../../src/comun/theme";
import { Headline, Icon, useIn, usePop } from "../../../src/comun/ui";
import { Baldosa, Pie, Rotulo, Vecino, useT } from "./piezas";
import { AT, CIERRE_LEN, en } from "./timeline";

const sube = (p: number, px = 26) => ({ opacity: p, transform: `translateY(${(1 - p) * px}px)` });
const card: React.CSSProperties = { position: "absolute", boxSizing: "border-box", background: "#fff", border: `2px solid ${C.line}`, borderRadius: 24, boxShadow: shadowCard };

const INDICE = ["Las dos vías", "La campaña", "El costo", "El resultado"];

/** 1. Intro: la portada del PDF, en blanco (VIDEOS.md: todo video empieza y termina en blanco). */
export const Intro: React.FC = () => {
  const logo = usePop(0.05);
  const eyebrow = useIn(0.15, 0.5);
  const titulo = useIn(0.3, 0.65);
  const lead = useIn(1.1, 0.5);
  const pills = INDICE.map((_, i) => usePop(0.9 + i * 0.08));
  return (
    <AbsoluteFill style={{ background: C.bg }}>
      <div style={{ position: "absolute", left: 0, right: 0, top: 62, display: "flex", justifyContent: "center", transform: `scale(${logo})` }}>
        <Img src={staticFile("marca/atentina-logo.svg")} style={{ width: 300 }} />
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 186, textAlign: "center", fontFamily: F.mono, fontSize: 24, letterSpacing: "0.1em", color: C.accent, opacity: eyebrow }}>
        PROPUESTA · MUNICIPALIDAD DE RÍO SEGUNDO · NOVIEMBRE 2026
      </div>
      <div style={{
        position: "absolute", left: 0, right: 0, top: 240, textAlign: "center", fontFamily: F.display, fontWeight: 800, fontSize: 80,
        lineHeight: 1.1, color: C.ink, letterSpacing: "-0.02em", ...sube(titulo, 22),
      }}>
        Conocer a sus vecinos,<br /><span style={{ color: C.accent }}>antes de que todos lo pregunten.</span>
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 452, textAlign: "center", fontFamily: F.body, fontSize: 36, color: C.ink2, opacity: lead }}>
        Encuestas ciudadanas por WhatsApp, con respuesta medible.
      </div>
      <div style={{ position: "absolute", left: 120, right: 120, top: 588, display: "flex", justifyContent: "center", gap: 20 }}>
        {INDICE.map((s, i) => (
          <div key={s} style={{
            display: "flex", alignItems: "center", gap: 16, borderRadius: 18, padding: "18px 28px", background: "#fff", border: `2px solid ${i === 0 ? C.accent : C.line}`,
            boxShadow: shadowCard, transform: `scale(${pills[i]})`, opacity: Math.min(1, pills[i] * 1.5),
          }}>
            <span style={{ fontFamily: F.display, fontWeight: 800, fontSize: 28, color: i === 0 ? C.accent : C.muted }}>{i + 1}</span>
            <span style={{ fontFamily: F.body, fontWeight: 700, fontSize: 28, color: C.ink, whiteSpace: "nowrap" }}>{s}</span>
          </div>
        ))}
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 760, textAlign: "center", fontFamily: F.body, fontSize: 29, color: C.ink2, opacity: useIn(1.5, 0.5) }}>
        Dos caminos para llegar a los vecinos, <b style={{ color: C.ink }}>con cada respuesta medida.</b>
      </div>
    </AbsoluteFill>
  );
};

/** 2. Las dos vías, presentadas juntas: la campaña de Meta y la prueba de concepto telefónica. */
export const Vias: React.FC = () => {
  const izq = useIn(0.25, 0.55);
  const der = useIn(0.55, 0.55);
  const chat = useIn(en("a2", "en el chat") - 0.1, 0.4);
  const mismos = useIn(en("a3", "adultos mayores") - 0.2, 0.5);
  const foco = useIn(AT.a3 - 0.15, 0.4);
  return (
    <AbsoluteFill>
      <Headline eyebrow="Dos formas de llegar al vecino" text="Una encuesta," accent="dos caminos." />

      <div style={{ ...card, left: 120, top: 290, width: 820, height: 440, padding: "34px 38px", border: `2px solid ${C.accent}`, ...sube(izq, 30) }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 20 }}>
          <Rotulo>La actual y más efectiva</Rotulo>
          <Baldosa size={58}><Icon name="wa" size={34} color="#fff" /></Baldosa>
        </div>
        <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 44, lineHeight: 1.1, color: C.ink, letterSpacing: "-0.01em", marginTop: 18 }}>
          Anuncios de Meta con Click-to-WhatsApp
        </div>
        <div style={{ fontFamily: F.body, fontSize: 27, lineHeight: 1.32, color: C.ink2, marginTop: 14 }}>
          El vecino hace clic en el anuncio de Facebook o Instagram y contesta la encuesta en el chat que él mismo inicia.
        </div>
        <div style={{ position: "absolute", left: 38, right: 38, bottom: 26, display: "flex", alignItems: "center", gap: 14 }}>
          {["Facebook", "Instagram"].map((x) => (
            <div key={x} style={{ padding: "8px 18px", borderRadius: 999, background: C.surface2, fontFamily: F.body, fontWeight: 700, fontSize: 22, color: C.ink2 }}>{x}</div>
          ))}
          <svg width={54} height={26}><path d="M4 13 H38 M28 4 L40 13 L28 22" stroke={C.accent} strokeWidth={4} fill="none" strokeLinecap="round" strokeLinejoin="round" /></svg>
          <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "8px 18px", borderRadius: 999, background: C.accentSoft, border: `2px solid ${chat > 0.5 ? C.accent : "#c9d6fb"}`, fontFamily: F.body, fontWeight: 800, fontSize: 22, color: C.accent2, transform: `scale(${1 + 0.05 * chat * (1 - chat) * 4})` }}>
            <Icon name="wa" size={22} color={C.wa} />WhatsApp
            <span style={{ opacity: chat }}><Icon name="check" size={22} color={C.ok} /></span>
          </div>
        </div>
      </div>

      <div style={{ ...card, left: 980, top: 290, width: 820, height: 440, padding: "34px 38px", border: `2px solid ${C.ok}`, ...sube(der, 30), transform: `translateY(${(1 - der) * 30}px) scale(${1 + 0.012 * foco})` }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 20 }}>
          <Rotulo color={C.ok}>En paralelo, sin cargo</Rotulo>
          <Baldosa size={58} gris><Icon name="phone" size={34} color="#fff" /></Baldosa>
        </div>
        <div style={{ display: "flex", alignItems: "baseline", gap: 16, marginTop: 12 }}>
          <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 86, lineHeight: 1, color: C.ink, letterSpacing: "-0.02em" }}>50</div>
          <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 40, lineHeight: 1.1, color: C.ink }}>llamadas salientes</div>
        </div>
        <div style={{ fontFamily: F.body, fontSize: 27, lineHeight: 1.32, color: C.ink2, marginTop: 16 }}>
          La vía telefónica tradicional, a <b style={{ color: C.ink }}>adultos mayores</b>: los que responden por teléfono y no hacen clic en anuncios.
        </div>
        <div style={{ position: "absolute", left: 38, bottom: 30, display: "flex", alignItems: "center", gap: 12, padding: "10px 20px", borderRadius: 999, background: C.okSoft, border: `2px solid #9fd4b6`, fontFamily: F.body, fontWeight: 800, fontSize: 23, color: C.ok }}>
          <Icon name="check" size={24} color={C.ok} />Estrato de control
        </div>
      </div>

      <div style={{ position: "absolute", left: 120, right: 120, top: 790, display: "flex", alignItems: "center", gap: 18, fontFamily: F.body, fontSize: 31, color: C.ink2, opacity: mismos }}>
        <Vecino size={34} color={C.accent} />
        La misma encuesta, en dos canales, <b style={{ color: C.ink }}>en el mismo panel.</b>
      </div>
      <Pie fuente="Dos vías de la propuesta de Atentina, noviembre de 2026." />
    </AbsoluteFill>
  );
};

/** 8. Cierre en blanco: solo la pregunta, y el contacto de Atentina chico abajo. */
export const Cierre: React.FC = () => {
  const logo = usePop(0.1);
  const line = useIn(0.35, 0.65);
  const contacto = useIn(AT.a13 + 0.6, 0.6);
  const t = useT();
  const fin = interpolate(t, [CIERRE_LEN - 1.2, CIERRE_LEN - 0.15], [1, 0], CLAMP);
  return (
    <AbsoluteFill style={{ background: C.bg }}>
      <AbsoluteFill style={{ opacity: fin }}>
        <div style={{ position: "absolute", left: 0, right: 0, top: 176, display: "flex", justifyContent: "center", transform: `scale(${logo})` }}>
          <Img src={staticFile("marca/atentina-logo.svg")} style={{ width: 340 }} />
        </div>
        <div style={{
          position: "absolute", left: 0, right: 0, top: 356, textAlign: "center", fontFamily: F.display, fontWeight: 800,
          fontSize: 96, lineHeight: 1.1, color: C.ink, letterSpacing: "-0.02em", ...sube(line, 24),
        }}>
          ¿Agendamos una reunión<br /><span style={{ color: C.accent }}>personalmente?</span>
        </div>
        <div style={{ position: "absolute", left: 0, right: 0, top: 686, textAlign: "center", opacity: contacto }}>
          <div style={{ fontFamily: F.body, fontWeight: 700, fontSize: 30, color: C.ink }}>Contacto: Laureano Arcanio</div>
          <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 60, color: C.ink, marginTop: 10 }}>0800-220-1233</div>
          <div style={{ fontFamily: F.mono, fontSize: 24, color: C.muted, marginTop: 12 }}>
            atentina.com.ar · hola@atentina.com.ar · WhatsApp +54 9 351 700-2592
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  );
};
