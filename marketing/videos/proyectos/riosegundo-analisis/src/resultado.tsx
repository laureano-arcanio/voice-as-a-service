import React from "react";
import { AbsoluteFill } from "remotion";
import { C, F, shadowCard } from "../../../src/comun/theme";
import { Headline, Icon, useIn } from "../../../src/comun/ui";
import { Pie, Rotulo } from "./piezas";
import { AT, en } from "./timeline";

const sube = (p: number, px = 26) => ({ opacity: p, transform: `translateY(${(1 - p) * px}px)` });
const card: React.CSSProperties = { position: "absolute", boxSizing: "border-box", background: "#fff", border: `2px solid ${C.line}`, borderRadius: 24, boxShadow: shadowCard };

const Dato: React.FC<{ x: number; y: number; p: number; fig: React.ReactNode; texto: React.ReactNode; fuente: string; fuenteColor?: string; borde?: string }> = ({
  x, y, p, fig, texto, fuente, fuenteColor = C.muted, borde = C.accent,
}) => (
  <div style={{ ...card, left: x, top: y, width: 820, height: 252, padding: "0 34px", display: "flex", alignItems: "center", gap: 28, borderLeft: `10px solid ${borde}`, ...sube(p) }}>
    <div style={{ width: 340, flexShrink: 0 }}>{fig}</div>
    <div style={{ flex: 1 }}>
      <div style={{ fontFamily: F.body, fontSize: 29, lineHeight: 1.28, color: C.ink }}>{texto}</div>
      <div style={{ fontFamily: F.mono, fontSize: 18, color: fuenteColor, marginTop: 12 }}>{fuente}</div>
    </div>
  </div>
);

/** 6. Qué resultado esperar: las cifras del PDF y la línea de base del teléfono. */
export const Resultado: React.FC = () => {
  const d1 = useIn(0.3, 0.5);
  const d2 = useIn(en("a9", "treinta y siete") - 0.3, 0.5);
  const d3 = useIn(AT.a10 + 0.1, 0.5);
  const d4 = useIn(en("a10", "Las telefónicas") - 0.2, 0.5);
  const banda = useIn(en("a11", "Quinientas") - 0.2, 0.55);
  return (
    <AbsoluteFill>
      <Headline eyebrow="Qué resultado esperar" text="El canal ya está" accent="en el bolsillo de los vecinos." size={60} />

      <Dato x={120} y={270} p={d1}
        fig={<div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 92, lineHeight: 1, color: C.ink, letterSpacing: "-0.03em" }}>93,5 %</div>}
        texto={<>De los <b>internautas mayores de 16</b> en Argentina usa WhatsApp.</>}
        fuente="Del Sur Diario, oct-2026" />
      <Dato x={980} y={270} p={d2}
        fig={<div style={{ display: "flex", alignItems: "baseline", gap: 12 }}><span style={{ fontFamily: F.display, fontWeight: 800, fontSize: 92, lineHeight: 1, color: C.ink, letterSpacing: "-0.03em" }}>37</span><span style={{ fontFamily: F.display, fontWeight: 800, fontSize: 38, color: C.accent }}>veces</span></div>}
        texto={<>Lo abre <b>por día</b>.</>}
        fuente="El canal ya está abierto" />
      <Dato x={120} y={552} p={d3} borde={C.accent}
        fig={
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <div>
              <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 54, lineHeight: 1, color: C.ink, letterSpacing: "-0.03em", whiteSpace: "nowrap" }}>60 %</div>
              <div style={{ fontFamily: F.mono, fontSize: 17, color: C.muted, marginTop: 4 }}>inicia</div>
            </div>
            <span style={{ fontFamily: F.display, fontWeight: 800, fontSize: 40, color: C.accent }}>→</span>
            <div>
              <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 54, lineHeight: 1, color: C.accent, letterSpacing: "-0.03em", whiteSpace: "nowrap" }}>92 %</div>
              <div style={{ fontFamily: F.mono, fontSize: 17, color: C.muted, marginTop: 4 }}>completa</div>
            </div>
          </div>
        }
        texto={<>Inician la encuesta y, de esos, <b>la completan</b>.</>}
        fuente="IPA/J-PAL, 2015" />
      <Dato x={980} y={552} p={d4} borde={C.warn}
        fig={<div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 92, lineHeight: 1, color: C.warn, letterSpacing: "-0.03em" }}>5-7 %</div>}
        texto={<>Es lo que queda el <b>teléfono discado</b>.</>}
        fuente="La línea de base a vencer" fuenteColor={C.warn} />

      <div style={{
        position: "absolute", left: 120, right: 120, top: 838, height: 132, boxSizing: "border-box", padding: "0 38px",
        display: "flex", alignItems: "center", gap: 28, background: C.accent, borderRadius: 24, boxShadow: "0 14px 34px rgba(36,86,230,.28)", ...sube(banda, 18),
      }}>
        <div style={{ width: 62, height: 62, borderRadius: 18, background: "rgba(255,255,255,.16)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0 }}>
          <Icon name="users" size={34} color="#fff" />
        </div>
        <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 40, lineHeight: 1.15, color: "#fff", letterSpacing: "-0.01em" }}>
          500 encuestas completas <span style={{ color: "#cfdcff" }}>→</span> ±4-5 puntos de margen, con 95 % de confianza.
        </div>
      </div>

      <Pie fuente="Del Sur Diario (oct-2026); IPA/J-PAL (2015); El Confidencial (nov-2025)." />
    </AbsoluteFill>
  );
};

const SEGURA = [
  "Meta prohíbe las campañas políticas en su API: esos mensajes se rechazan o suspenden la cuenta.",
  "Acá el chat lo inicia el vecino: opt-in real, sin mensajes masivos.",
  "La conversación corre en la ventana de servicio de 24 horas.",
];
const CONVIERTE = [
  "93,5 % de los internautas mayores de 16 usa WhatsApp y lo abre 37 veces por día.",
  "60 % inicia la encuesta y 92 % de los que inician la completa.",
  "El teléfono discado queda en 5-7 %.",
];

/** 7. Conclusión: la vía segura y la que más convierte; la llamada, como control. */
export const Conclusion: React.FC = () => {
  const izq = useIn(0.3, 0.5);
  const der = useIn(0.55, 0.5);
  const seg = SEGURA.map((_, i) => useIn(0.6 + i * 0.3, 0.4));
  const conv = CONVIERTE.map((_, i) => useIn(0.8 + i * 0.3, 0.4));
  const pie = useIn(en("a12", "Las llamadas") - 0.2, 0.5);
  return (
    <AbsoluteFill>
      <Headline eyebrow="La conclusión" text="WhatsApp es la vía segura," accent="y la que más convierte." size={60} />

      <div style={{ ...card, left: 120, top: 276, width: 820, height: 466, padding: "30px 36px", border: `2px solid #9fd4b6`, borderLeft: `10px solid ${C.ok}`, background: "#f7fdf9", ...sube(izq) }}>
        <Rotulo color={C.ok}>Protege la cuenta de WhatsApp</Rotulo>
        <div style={{ display: "grid", gap: 18, marginTop: 22 }}>
          {SEGURA.map((s, i) => (
            <div key={s} style={{ display: "flex", alignItems: "flex-start", gap: 14, fontFamily: F.body, fontSize: 26, lineHeight: 1.3, color: C.ink, ...sube(seg[i], 12) }}>
              <Icon name="check" size={28} color={C.ok} />{s}
            </div>
          ))}
        </div>
      </div>

      <div style={{ ...card, left: 980, top: 276, width: 820, height: 466, padding: "30px 36px", border: `2px solid ${C.accent}`, borderLeft: `10px solid ${C.accent}`, background: C.accentSoft, ...sube(der) }}>
        <Rotulo>Maximiza la conversión</Rotulo>
        <div style={{ display: "grid", gap: 18, marginTop: 22 }}>
          {CONVIERTE.map((s, i) => (
            <div key={s} style={{ display: "flex", alignItems: "flex-start", gap: 14, fontFamily: F.body, fontSize: 26, lineHeight: 1.3, color: C.ink, ...sube(conv[i], 12) }}>
              <Icon name="check" size={28} color={C.accent} />{s}
            </div>
          ))}
        </div>
      </div>

      <div style={{ position: "absolute", left: 120, right: 120, top: 790, height: 112, boxSizing: "border-box", padding: "0 34px", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 30, background: "#fff", border: `2px solid ${C.line}`, borderRadius: 22, boxShadow: shadowCard, ...sube(pie, 16) }}>
        <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
          <div style={{ width: 58, height: 58, borderRadius: 16, background: C.surface2, display: "flex", alignItems: "center", justifyContent: "center" }}>
            <Icon name="phone" size={32} color={C.ink2} />
          </div>
          <div style={{ fontFamily: F.body, fontSize: 28, color: C.ink2 }}>
            Las llamadas quedan como <b style={{ color: C.ink }}>complemento de control.</b>
          </div>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: 10, padding: "10px 22px", borderRadius: 999, background: C.accentSoft, border: `2px solid #c9d6fb`, fontFamily: F.body, fontWeight: 800, fontSize: 24, color: C.accent2, whiteSpace: "nowrap" }}>
          <Icon name="wa" size={24} color={C.wa} />Click-to-WhatsApp
        </div>
      </div>

      <Pie fuente="Fuentes: Del Sur Diario (oct-2026); IPA/J-PAL (2015); política de WhatsApp Business de Meta." />
    </AbsoluteFill>
  );
};
