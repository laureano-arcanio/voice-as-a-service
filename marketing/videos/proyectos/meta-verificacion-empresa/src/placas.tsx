import React from "react";
import { AbsoluteFill, Img, staticFile } from "remotion";
import { C, F, shadowCard } from "../../../src/comun/theme";
import { Icon, Link, Pill, useIn, usePop } from "../../../src/comun/ui";

/** Las placas del tutorial: apertura, para qué sirve, requisitos, el recorrido, los vencimientos y el cierre. */

const Logo: React.FC<{ ancho: number; at?: number }> = ({ ancho, at = 0.1 }) => {
  const p = usePop(at);
  return (
    <div style={{ position: "absolute", left: 0, right: 0, top: 96, display: "flex", justifyContent: "center", transform: `scale(${p})`, opacity: Math.min(1, p * 1.4) }}>
      <Img src={staticFile("marca/atentina-logo.svg")} style={{ width: ancho }} />
    </div>
  );
};

/** 1 · Apertura: qué se hace y para qué, en blanco con el logo oscuro. */
export const Intro: React.FC = () => {
  const eyebrow = useIn(0.5, 0.5);
  const titulo = useIn(0.8, 0.7);
  const remate = useIn(1.5, 0.6);
  const pie = useIn(2.4, 0.6);
  return (
    <AbsoluteFill style={{ background: C.bg }}>
      <Logo ancho={330} />
      <div style={{ position: "absolute", left: 0, right: 0, top: 330, textAlign: "center", fontFamily: F.mono, fontSize: 25, letterSpacing: "0.1em", color: C.accent, opacity: eyebrow }}>
        TUTORIAL PARA CLIENTES
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 386, textAlign: "center", fontFamily: F.display, fontWeight: 800, fontSize: 82, lineHeight: 1.1, color: C.ink, opacity: titulo, letterSpacing: "-0.015em" }}>
        Verificar tu empresa en Meta,
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 486, textAlign: "center", fontFamily: F.display, fontWeight: 800, fontSize: 82, lineHeight: 1.1, color: C.accent, opacity: remate, letterSpacing: "-0.015em" }}>
        paso a paso.
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 668, display: "flex", justifyContent: "center", gap: 18, opacity: pie }}>
        {["Plantillas de WhatsApp", "Llamadas al número", "Es gratis", "Una sola vez"].map((t) => (
          <Pill key={t} bg={C.surface2} fg={C.ink2}>{t}</Pill>
        ))}
      </div>
    </AbsoluteFill>
  );
};

/** 2 · Para qué sirve: los dos niveles de mensajería. */
export const Porque: React.FC = () => {
  const izq = usePop(0.4);
  const der = usePop(2.6);
  const titulo = useIn(0.2, 0.6);
  const pie = useIn(1.2, 0.5);
  const Tarjeta: React.FC<{ on: boolean; p: number; kicker: string; num: string; linea: string; abajo: string }> = ({ on, p, kicker, num, linea, abajo }) => (
    <div style={{
      width: 690, height: 400, borderRadius: 32, padding: "40px 44px", boxSizing: "border-box",
      background: on ? C.accent : "#fff", border: `2px solid ${on ? C.accent : C.line}`, boxShadow: shadowCard,
      transform: `scale(${0.96 + p * 0.04})`, opacity: Math.min(1, p * 1.3),
      display: "flex", flexDirection: "column", justifyContent: "space-between",
    }}>
      <div style={{ fontFamily: F.mono, fontSize: 23, letterSpacing: "0.08em", color: on ? "#cddaff" : C.muted }}>{kicker}</div>
      <div>
        <div style={{ fontFamily: F.mono, fontSize: 110, fontWeight: 500, lineHeight: 1, color: on ? "#fff" : C.ink, fontVariantNumeric: "tabular-nums" }}>{num}</div>
        <div style={{ fontFamily: F.body, fontWeight: 700, fontSize: 30, color: on ? "#e7edff" : C.ink2, marginTop: 8 }}>{linea}</div>
      </div>
      <div style={{ display: "flex", alignItems: "center", gap: 12, fontFamily: F.body, fontWeight: 700, fontSize: 26, color: on ? "#fff" : C.muted }}>
        <Icon name={on ? "check" : "missed"} size={30} color={on ? "#fff" : C.warn} />
        {abajo}
      </div>
    </div>
  );
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", left: 100, top: 90, opacity: titulo }}>
        <div style={{ fontFamily: F.mono, fontSize: 23, letterSpacing: "0.08em", color: C.accent }}>PARA QUÉ SIRVE</div>
        <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 60, color: C.ink, marginTop: 10, letterSpacing: "-0.015em" }}>
          Sin verificar, el número queda <span style={{ color: C.accent }}>en 250 por día.</span>
        </div>
      </div>
      <div style={{ position: "absolute", left: 100, top: 320, display: "flex", gap: 44 }}>
        <Tarjeta on={false} p={izq} kicker="SIN VERIFICAR" num="250" linea="conversaciones por día" abajo="sin llamadas de WhatsApp" />
        <Tarjeta on={der > 0.05} p={der} kicker="VERIFICADA" num="2.000" linea="conversaciones por día" abajo="llamadas y más volumen" />
      </div>
      <div style={{ position: "absolute", left: 100, top: 790, fontFamily: F.mono, fontSize: 20, color: C.muted, opacity: pie }}>
        niveles de mensajería de Meta · llamadas de WhatsApp por SIP
      </div>
    </AbsoluteFill>
  );
};

/** 3 · Requisitos: tres datos que tienen que coincidir. */
export const Requisitos: React.FC = () => {
  const titulo = useIn(0.2, 0.6);
  const items = [
    { n: "01", t: "Administrador del portfolio", d: "con control total de la cuenta de empresa" },
    { n: "02", t: "Razón social como en el documento", d: "letra por letra, sin abreviar" },
    { n: "03", t: "Correo del dominio de la empresa", d: "no un correo personal" },
  ];
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", left: 100, top: 84, opacity: titulo }}>
        <div style={{ fontFamily: F.mono, fontSize: 23, letterSpacing: "0.08em", color: C.accent }}>ANTES DE EMPEZAR</div>
        <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 68, color: C.ink, marginTop: 10, letterSpacing: "-0.015em" }}>
          Tres datos, <span style={{ color: C.accent }}>exactos.</span>
        </div>
      </div>
      <div style={{ position: "absolute", left: 100, top: 290, display: "flex", gap: 30 }}>
        {items.map((i, k) => {
          const p = usePop(1.0 + k * 0.75);
          return (
            <div key={i.n} style={{
              width: 550, height: 250, background: "#fff", border: `2px solid ${C.line}`, borderRadius: 28, padding: "30px 34px",
              boxSizing: "border-box", boxShadow: shadowCard, transform: `translateY(${(1 - p) * 24}px)`, opacity: Math.min(1, p * 1.3),
            }}>
              <div style={{ fontFamily: F.mono, fontSize: 40, color: C.accent }}>{i.n}</div>
              <div style={{ fontFamily: F.body, fontWeight: 800, fontSize: 34, color: C.ink, marginTop: 14, lineHeight: 1.15 }}>{i.t}</div>
              <div style={{ fontFamily: F.body, fontWeight: 600, fontSize: 24, color: C.muted, marginTop: 8 }}>{i.d}</div>
            </div>
          );
        })}
      </div>
      <NotaPlaca at={3.4} tono="warn">La mayoría de los rechazos es <b>por un dato que no coincide.</b></NotaPlaca>
      <div style={{ position: "absolute", left: 100, top: 700, fontFamily: F.mono, fontSize: 20, color: C.muted, opacity: useIn(4.2, 0.5) }}>
        portfolio = la cuenta de empresa de Meta
      </div>
    </AbsoluteFill>
  );
};

const NotaPlaca: React.FC<{ at: number; tono?: "warn" | "accent"; children: React.ReactNode }> = ({ at, tono = "accent", children }) => {
  const p = useIn(at, 0.55);
  const warn = tono === "warn";
  return (
    <div style={{
      position: "absolute", left: 100, top: 590, background: warn ? C.warnSoft : C.accentSoft, color: warn ? C.warn : C.accent2,
      border: `2px solid ${warn ? "#f5c6c0" : "#cfdcff"}`, borderRadius: 20, padding: "20px 30px", maxWidth: 1120,
      fontFamily: F.body, fontWeight: 600, fontSize: 30, opacity: p, transform: `translateY(${(1 - p) * 16}px)`,
    }}>
      {children}
    </div>
  );
};

/** 4 · El recorrido: cinco pasos y la rama alternativa por documentos. */
export const Recorrido: React.FC = () => {
  const nodos = ["Entrar", "Tus datos", "El registro", "Documentos y correo", "La revisión"];
  const W = 1920;
  const x0 = 130;
  const paso = 350;
  const y = 430;
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", left: 100, top: 84 }}>
        <div style={{ fontFamily: F.mono, fontSize: 23, letterSpacing: "0.08em", color: C.accent, opacity: useIn(0.15, 0.4) }}>EL RECORRIDO</div>
        <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 68, color: C.ink, marginTop: 10, letterSpacing: "-0.015em", opacity: useIn(0.3, 0.6) }}>
          Cinco pasos y <span style={{ color: C.accent }}>un atajo.</span>
        </div>
      </div>
      <svg width={W} height={1080} style={{ position: "absolute", inset: 0 }}>
        {nodos.map((_, i) => i > 0 ? (
          <Link key={i} d={`M ${x0 + (i - 1) * paso + 108} ${y} L ${x0 + i * paso - 8} ${y}`} color={C.accent} opacity={0.55}
            width={5} />
        ) : null)}
        <Link d={`M ${x0 + 2 * paso + 100} ${y + 78} C ${x0 + 2 * paso + 180} ${y + 250}, ${x0 + 3 * paso + 40} ${y + 250}, ${x0 + 3 * paso + 100} ${y + 90}`}
          color={C.warn} opacity={0.75} width={5} />
      </svg>
      {nodos.map((t, i) => {
        const p = usePop(0.6 + i * 0.55);
        const on = i === 3;
        return (
          <div key={t} style={{
            position: "absolute", left: x0 + i * paso, top: y - 56, width: 216,
            background: on ? C.accent : "#fff", border: `2px solid ${on ? C.accent : C.line}`, borderRadius: 26,
            padding: "22px 20px", boxSizing: "border-box", textAlign: "center", boxShadow: shadowCard,
            transform: `scale(${0.9 + p * 0.1})`, opacity: Math.min(1, p * 1.3),
          }}>
            <div style={{ fontFamily: F.mono, fontSize: 34, color: on ? "#fff" : C.accent }}>{i + 1}</div>
            <div style={{ fontFamily: F.body, fontWeight: 800, fontSize: 25, color: on ? "#fff" : C.ink, marginTop: 6, lineHeight: 1.15 }}>{t}</div>
          </div>
        );
      })}
      <div style={{ position: "absolute", left: x0 + 2 * paso + 120, top: y + 210, width: 560, fontFamily: F.body, fontWeight: 700, fontSize: 25, color: C.warn, opacity: useIn(4.4, 0.6) }}>
        si el teléfono del registro no sirve, se verifica por documentos
      </div>
    </AbsoluteFill>
  );
};

/** 20 · Los vencimientos: el código y el documento. */
export const Vencimientos: React.FC = () => {
  const tarjetas = [
    { icono: "clock" as const, kicker: "EL CÓDIGO", dato: "60", unidad: "minutos", texto: "El código de confirmación vence a la hora.", pie: "Si se vence, pedí otro." },
    { icono: "calendar" as const, kicker: "EL DOCUMENTO", dato: "Vigente", unidad: "", texto: "Tiene que estar vigente y a nombre de la empresa.", pie: "Un papel caducado se rechaza." },
  ];
  return (
    <AbsoluteFill>
      <div style={{ position: "absolute", left: 100, top: 84 }}>
        <div style={{ fontFamily: F.mono, fontSize: 23, letterSpacing: "0.08em", color: C.warn, opacity: useIn(0.15, 0.4) }}>CUIDADO</div>
        <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 68, color: C.ink, marginTop: 10, letterSpacing: "-0.015em", opacity: useIn(0.3, 0.6) }}>
          Dos cosas <span style={{ color: C.accent }}>vencen.</span>
        </div>
      </div>
      <div style={{ position: "absolute", left: 100, top: 300, display: "flex", gap: 40 }}>
        {tarjetas.map((t, i) => {
          const p = usePop(0.8 + i * 0.5);
          return (
            <div key={t.kicker} style={{
              width: 800, height: 430, background: "#fff", border: `2px solid ${C.line}`, borderRadius: 30, padding: "34px 38px",
              boxSizing: "border-box", boxShadow: shadowCard, transform: `translateY(${(1 - p) * 24}px)`, opacity: Math.min(1, p * 1.3),
              display: "flex", flexDirection: "column", gap: 8,
            }}>
              <div style={{ display: "flex", alignItems: "center", gap: 14, fontFamily: F.mono, fontSize: 21, letterSpacing: "0.08em", color: C.warn }}>
                <Icon name={t.icono} size={30} color={C.warn} />{t.kicker}
              </div>
              <div style={{ fontFamily: F.mono, fontSize: t.unidad ? 86 : 62, fontWeight: 500, color: C.ink, lineHeight: 1.05 }}>
                {t.dato} {t.unidad ? <span style={{ fontSize: 40, color: C.muted }}>{t.unidad}</span> : null}
              </div>
              <div style={{ fontFamily: F.body, fontWeight: 600, fontSize: 28, color: C.ink2, lineHeight: 1.3 }}>{t.texto}</div>
              <div style={{ fontFamily: F.body, fontWeight: 800, fontSize: 26, color: C.ok, marginTop: "auto" }}>{t.pie}</div>
            </div>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

/** 23 · Cierre: queda en revisión y a quién escribirle. Sin ofrecer activar nada. */
export const Cierre: React.FC = () => {
  const titulo = useIn(0.5, 0.7);
  const linea = useIn(1.6, 0.6);
  const cta = useIn(3.2, 0.6);
  const pie = useIn(4.2, 0.6);
  return (
    <AbsoluteFill style={{ background: C.bg }}>
      <Logo ancho={300} />
      <div style={{ position: "absolute", left: 0, right: 0, top: 372, textAlign: "center", fontFamily: F.display, fontWeight: 800, fontSize: 84, lineHeight: 1.1, color: C.ink, opacity: titulo, letterSpacing: "-0.015em" }}>
        Queda <span style={{ color: C.accent }}>en revisión.</span>
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 492, textAlign: "center", fontFamily: F.body, fontWeight: 600, fontSize: 32, color: C.ink2, opacity: linea }}>
        Cuando Meta responda: el correo y el Centro de seguridad.
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 574, textAlign: "center", fontFamily: F.body, fontWeight: 700, fontSize: 28, color: C.muted, opacity: linea }}>
        Si algo no coincide, escribinos.
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 650, display: "flex", justifyContent: "center", gap: 20, opacity: cta, transform: `translateY(${(1 - cta) * 14}px)` }}>
        <div style={{ background: C.accent, color: "#fff", borderRadius: 999, padding: "16px 38px", fontFamily: F.mono, fontSize: 32 }}>app.atentina.com.ar</div>
        <div style={{ background: C.okSoft, color: C.wa, border: `2px solid #c6e9d5`, borderRadius: 999, padding: "16px 38px", fontFamily: F.mono, fontSize: 32 }}>
          WhatsApp 351 700-2592
        </div>
      </div>
      <div style={{ position: "absolute", left: 0, right: 0, top: 776, textAlign: "center", fontFamily: F.mono, fontSize: 21, color: C.muted, opacity: pie }}>
        La activación del número y de las llamadas se ve en otro video
      </div>
    </AbsoluteFill>
  );
};
