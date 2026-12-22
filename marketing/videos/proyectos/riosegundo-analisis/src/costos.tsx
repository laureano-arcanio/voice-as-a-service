import React from "react";
import { AbsoluteFill, interpolate } from "remotion";
import { C, CLAMP, F, shadowCard } from "../../../src/comun/theme";
import { Headline, Icon, useIn } from "../../../src/comun/ui";
import { Baldosa, Pie, Rotulo, useT } from "./piezas";
import { AT, COSTOS_LEN, en } from "./timeline";

const sube = (p: number, px = 26) => ({ opacity: p, transform: `translateY(${(1 - p) * px}px)` });

const Tarjeta: React.FC<{
  x: number; y: number; p: number; rotulo: string; rotuloColor?: string; cifra: string; sub: string; detalle: string;
  icono: React.ReactNode; color?: string; destacada?: boolean;
}> = ({ x, y, p, rotulo, rotuloColor = C.muted, cifra, sub, detalle, icono, color = C.accent, destacada }) => (
  <div style={{
    position: "absolute", left: x, top: y, width: 820, height: 280, boxSizing: "border-box", padding: "26px 34px",
    background: destacada ? "#f7fdf9" : "#fff", border: `2px solid ${destacada ? color : C.line}`, borderLeft: `10px solid ${color}`,
    borderRadius: 24, boxShadow: shadowCard, ...sube(p),
  }}>
    <div style={{ display: "flex", alignItems: "flex-start", justifyContent: "space-between", gap: 18 }}>
      <Rotulo color={rotuloColor}>{rotulo}</Rotulo>
      {icono}
    </div>
    <div style={{ marginTop: 8 }}>
      <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 72, lineHeight: 1, color: C.ink, letterSpacing: "-0.025em", fontVariantNumeric: "tabular-nums" }}>{cifra}</div>
      <div style={{ fontFamily: F.body, fontWeight: 700, fontSize: 28, color: C.ink2, marginTop: 4 }}>{sub}</div>
    </div>
    <div style={{ position: "absolute", left: 34, right: 34, bottom: 22, paddingTop: 10, borderTop: `2px solid ${C.line}`, fontFamily: F.body, fontSize: 23, lineHeight: 1.28, color: C.ink2 }}>
      {detalle}
    </div>
  </div>
);

/** 5. Cómo se desglosa el costo: las cuatro cifras del presupuesto del PDF, sin redondear distinto. */
export const Costos: React.FC = () => {
  const c1 = useIn(0.3, 0.5);
  const c2 = useIn(en("a7", "Cero coma") - 0.15, 0.5);
  const c3 = useIn(AT.a8 + 0.1, 0.5);
  const c4 = useIn(AT.a8 + 0.1, 0.5);
  const nota = useIn(en("a7", "La campaña de Meta") - 0.2, 0.5);
  // Última escena del video (v3): fundido a blanco después de la voz.
  const t = useT();
  const L = COSTOS_LEN;
  const fin = interpolate(t, [L - 0.9, L - 0.1], [0, 1], CLAMP);
  return (
    <AbsoluteFill>
      <Headline eyebrow="Cómo se desglosa el costo" text="Cuatro cifras," accent="sin sorpresas." size={62} />

      <Tarjeta x={120} y={270} p={c1} rotulo="WhatsApp · Atentina" cifra="ARS 100.000" sub="por cada 500 conversaciones"
        detalle="3 o 4 turnos de la encuesta por conversación."
        icono={<Baldosa size={54}><Icon name="wa" size={30} color="#fff" /></Baldosa>} />
      <Tarjeta x={980} y={270} p={c2} rotulo="WhatsApp · Meta" cifra="USD 0,026" sub="por mensaje"
        detalle="La facturación de la plataforma por los mensajes del chat."
        icono={<Baldosa size={54} bg="linear-gradient(135deg, #94a3b8, #64748b)"><Icon name="web" size={30} color="#fff" /></Baldosa>} />
      <Tarjeta x={120} y={580} p={c3} rotulo="Teléfono · llamadas salientes" cifra="ARS 130.000" sub="por cada 500 llamadas"
        detalle="Capacidad: 200 a 500 llamadas por día."
        icono={<Baldosa size={54} bg="linear-gradient(135deg, #94a3b8, #64748b)"><Icon name="phone" size={30} color="#fff" /></Baldosa>} />
      <Tarjeta x={980} y={580} p={c4} rotulo="Prueba de concepto" rotuloColor={C.ok} cifra="50 llamadas" sub="sin cargo"
        detalle="Con informe de resultados incluido." destacada color={C.ok}
        icono={<Baldosa size={54} bg="linear-gradient(135deg, #34c07a, #13843f)"><Icon name="check" size={30} color="#fff" /></Baldosa>} />

      <div style={{
        position: "absolute", left: 120, right: 120, top: 900, display: "flex", alignItems: "center", gap: 12,
        fontFamily: F.body, fontSize: 23, color: C.ink2, opacity: nota,
      }}>
        <Icon name="chart" size={24} color={C.accent} />
        La campaña de Meta se factura por impresiones y va por cuenta del municipio.
      </div>

      <Pie fuente="Cotización de Atentina a noviembre de 2026. La campaña de Meta Ads se factura aparte, por impresiones." />
      <AbsoluteFill style={{ background: "#fff", opacity: fin }} />
    </AbsoluteFill>
  );
};
