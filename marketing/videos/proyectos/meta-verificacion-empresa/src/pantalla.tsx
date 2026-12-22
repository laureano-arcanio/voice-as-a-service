import React from "react";
import { Img, interpolate, Sequence, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { f } from "../../../src/comun/montaje";
import { C, CLAMP, EASE, F, shadowCard } from "../../../src/comun/theme";
import { useIn, usePop } from "../../../src/comun/ui";

/**
 * Capturas reales de Meta Business Suite a pantalla completa, con cámara, atenuado del resto y aros de acento.
 * Los datos del cliente están tapados en el PNG (`capturas/preparar.py`): acá no se dibuja nada sobre un dato.
 */

const CAP = "proyectos/meta-verificacion-empresa/capturas";

export const useT = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return frame / fps;
};

/** [t, z, cx, cy]: z multiplica el encuadre base (la captura cubre el cuadro) y (cx, cy), de 0 a 1, es el punto de
 * la imagen que queda en el centro. Con z < 1 la captura entra entera y se ve el fondo. */
export type Cam = [number, number, number, number];
export type Rect = [number, number, number, number];

const ease = (t: number, a: number, b: number) => interpolate(t, [a, b], [0, 1], { ...CLAMP, easing: EASE });
const win = (t: number, a: number, b: number, d = 0.3) => interpolate(t, [a, a + d, b - d, b], [0, 1, 1, 0], CLAMP);

/** Posición de la cámara en el instante t: escala final y punto de la imagen en el centro de la pantalla. */
export const camara = (cam: Cam[], t: number, iw: number, ih: number, W: number, H: number) => {
  let z = cam[0][1];
  let cx = cam[0][2];
  let cy = cam[0][3];
  for (let i = 1; i < cam.length; i++) {
    const [ta, za, xa, ya] = cam[i - 1];
    const [tb, zb, xb, yb] = cam[i];
    if (t <= ta) break;
    const p = ease(t, ta, tb);
    z = za + (zb - za) * p;
    cx = xa + (xb - xa) * p;
    cy = ya + (yb - ya) * p;
  }
  const base = Math.max(W / iw, H / ih);
  const s = base * z;
  const hw = W / 2 / s;
  const hh = H / 2 / s;
  const x = iw <= hw * 2 ? iw / 2 : Math.min(Math.max(cx * iw, hw), iw - hw);
  const y = ih <= hh * 2 ? ih / 2 : Math.min(Math.max(cy * ih, hh), ih - hh);
  return { s, x, y, base };
};

/** Un recuadro de la imagen (px) a la pantalla, con la cámara del momento. */
const aPantalla = (c: ReturnType<typeof camara>, r: Rect, W: number, H: number) => ({
  left: W / 2 + (r[0] - c.x) * c.s,
  top: H / 2 + (r[1] - c.y) * c.s,
  width: (r[2] - r[0]) * c.s,
  height: (r[3] - r[1]) * c.s,
});

export const Pantalla: React.FC<{
  img: string;
  iw: number;
  ih: number;
  cam: Cam[];
  /** Recuadro que queda limpio: el resto se atenúa con blanco. */
  foco?: Rect;
  focoAt?: number;
  atenuar?: number;
  /** Aros de acento, con su ventana de tiempo en segundos de la escena. */
  aros?: { r: Rect; a: number; b: number }[];
  /** Cruz de aviso sobre un recuadro (el teléfono que no recibe el código). */
  cruz?: { r: Rect; at: number };
  sombra?: boolean;
}> = ({ img, iw, ih, cam, foco, focoAt = 0.3, atenuar = 0.62, aros = [], cruz, sombra }) => {
  const { width: W, height: H } = useVideoConfig();
  const t = useT();
  const c = camara(cam, t, iw, ih, W, H);
  const ox = W / 2 - c.x * c.s;
  const oy = H / 2 - c.y * c.s;
  const velo = foco ? interpolate(t, [focoAt, focoAt + 0.5], [0, atenuar], CLAMP) : 0;
  const r = foco ? aPantalla(c, foco, W, H) : null;
  const x0 = r ? Math.max(-40, r.left) : 0;
  const x1 = r ? Math.min(W + 40, r.left + r.width) : 0;
  const y0 = r ? Math.max(-40, r.top) : 0;
  const y1 = r ? Math.min(H + 40, r.top + r.height) : 0;
  const veloStyle = { position: "absolute" as const, background: "#fff", opacity: velo };
  return (
    <div style={{ position: "absolute", inset: 0, overflow: "hidden", background: C.bg2 }}>
      <div style={{ position: "absolute", left: 0, top: 0, width: iw, height: ih, transformOrigin: "0 0",
        transform: `translate(${ox}px, ${oy}px) scale(${c.s})`,
        boxShadow: sombra ? "0 24px 70px rgba(11,18,32,0.16)" : undefined }}>
        <Img src={staticFile(`${CAP}/${img}`)} style={{ width: iw, height: ih, display: "block" }} />
      </div>
      {r ? (
        <>
          <div style={{ ...veloStyle, left: 0, top: 0, width: W, height: y0 }} />
          <div style={{ ...veloStyle, left: 0, top: y1, width: W, height: H - y1 }} />
          <div style={{ ...veloStyle, left: 0, top: y0, width: x0, height: y1 - y0 }} />
          <div style={{ ...veloStyle, left: x1, top: y0, width: W - x1, height: y1 - y0 }} />
        </>
      ) : null}
      {aros.map((a, i) => {
        const p = win(t, a.a, a.b);
        if (p <= 0) return null;
        const q = aPantalla(c, a.r, W, H);
        const pulso = 1 + 0.02 * Math.sin(t * 8) * p;
        return (
          <div key={i} style={{
            position: "absolute", left: q.left - 13, top: q.top - 11, width: q.width + 26, height: q.height + 22,
            border: "4px solid " + C.accent, borderRadius: 14, boxShadow: "0 0 0 9px rgba(36,86,230,0.16)",
            opacity: p, transform: `scale(${pulso})`,
          }} />
        );
      })}
      {cruz ? (() => {
        const p = interpolate(t, [cruz.at, cruz.at + 0.4], [0, 1], CLAMP);
        if (p <= 0) return null;
        const q = aPantalla(c, cruz.r, W, H);
        return (
          <svg width={W} height={H} style={{ position: "absolute", inset: 0, opacity: p }}>
            <line x1={q.left} y1={q.top} x2={q.left + q.width} y2={q.top + q.height} stroke={C.warn} strokeWidth={7} strokeLinecap="round" />
            <line x1={q.left + q.width} y1={q.top} x2={q.left} y2={q.top + q.height} stroke={C.warn} strokeWidth={7} strokeLinecap="round" />
          </svg>
        );
      })() : null}
    </div>
  );
};

/** Las tomas de una escena: cada una entra con un fundido corto en su ventana de tiempo. */
export const Tomas: React.FC<{ tomas: ({ t: number } & React.ComponentProps<typeof Pantalla>)[] }> = ({ tomas }) => (
  <>
    {tomas.map((toma, i) => {
      const desde = toma.t;
      const hasta = i + 1 < tomas.length ? tomas[i + 1].t : 999;
      const len = hasta - desde;
      return (
        <Sequence key={i} from={f(desde)} durationInFrames={f(len) + (i + 1 < tomas.length ? 5 : 0)} name={toma.img}>
          <Fundido>
            <Pantalla {...toma} />
          </Fundido>
        </Sequence>
      );
    })}
  </>
);

const Fundido: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const o = Math.min(
    interpolate(frame, [0, 6], [0, 1], CLAMP),
    interpolate(frame, [durationInFrames - 8, durationInFrames - 2], [1, 0], CLAMP),
  );
  return <div style={{ position: "absolute", inset: 0, opacity: o }}>{children}</div>;
};

/** Título de la escena: tarjeta blanca arriba a la izquierda, rótulo mono y frase con el remate en el acento. */
export const Titulo: React.FC<{ eyebrow: string; texto: string; acento?: string; at?: number; ancho?: number }> = ({
  eyebrow, texto, acento, at = 0.1, ancho = 640,
}) => {
  const p = useIn(at, 0.55);
  return (
    <div style={{
      position: "absolute", left: 40, top: 26, width: ancho, background: "rgba(255,255,255,0.97)", borderRadius: 22,
      padding: "18px 26px 22px", boxShadow: "0 14px 40px rgba(11,18,32,0.18)", border: `1px solid ${C.line}`,
      opacity: p, transform: `translateY(${(1 - p) * -18}px)`,
    }}>
      <div style={{ fontFamily: F.mono, fontSize: 19, letterSpacing: "0.08em", textTransform: "uppercase", color: C.accent }}>{eyebrow}</div>
      <div style={{ fontFamily: F.display, fontWeight: 800, fontSize: 34, lineHeight: 1.12, color: C.ink, marginTop: 6, letterSpacing: "-0.015em" }}>
        {texto} {acento ? <span style={{ color: C.accent }}>{acento}</span> : null}
      </div>
    </div>
  );
};

/** Rótulo anclado: tarjeta chica con un pico que apunta al control que se está mirando. */
export const Etiqueta: React.FC<{
  left: number; top: number; at?: number; out?: number; pico?: "abajo" | "arriba" | "izquierda" | "derecha";
  tono?: "accent" | "warn" | "ink"; size?: number; picoX?: number; picoY?: number; children: React.ReactNode;
}> = ({ left, top, at = 0.6, out, pico = "abajo", tono = "accent", size = 25, picoX, picoY, children }) => {
  const p = usePop(at) * (1 - useIn(out ?? 999, 0.3));
  if (p <= 0.01) return null;
  const bg = tono === "warn" ? C.warn : tono === "ink" ? C.ink : C.accent;
  const fg = "#fff";
  const picoStyle: React.CSSProperties =
    pico === "abajo" ? { left: picoX ?? 30, bottom: -12, borderLeft: "14px solid transparent", borderRight: "14px solid transparent", borderTop: `13px solid ${bg}` }
    : pico === "arriba" ? { left: picoX ?? 30, top: -12, borderLeft: "14px solid transparent", borderRight: "14px solid transparent", borderBottom: `13px solid ${bg}` }
    : pico === "izquierda" ? { left: -12, top: picoY ?? 22, borderTop: "14px solid transparent", borderBottom: "14px solid transparent", borderRight: `13px solid ${bg}` }
    : { right: -12, top: picoY ?? 22, borderTop: "14px solid transparent", borderBottom: "14px solid transparent", borderLeft: `13px solid ${bg}` };
  return (
    <div style={{
      position: "absolute", left, top, background: bg, color: fg, borderRadius: 16, padding: "12px 22px", maxWidth: 460,
      fontFamily: F.body, fontWeight: 700, fontSize: size, lineHeight: 1.25, boxShadow: "0 12px 30px rgba(11,18,32,0.28)",
      opacity: Math.min(1, p * 1.3), transform: `scale(${0.92 + p * 0.08})`,
    }}>
      {children}
      <span style={{ position: "absolute", width: 0, height: 0, ...picoStyle }} />
    </div>
  );
};

/** Lista de píldoras que se van sumando (país, tipo de empresa, registro). */
export const Leyenda: React.FC<{ items: { texto: string; at: number; tono?: "accent" | "ok" }[]; left?: number; top?: number }> = ({
  items, left = 1420, top = 300,
}) => (
  <div style={{ position: "absolute", left, top, display: "flex", flexDirection: "column", gap: 14 }}>
    {items.map((i, n) => {
      const p = usePop(i.at);
      if (p <= 0.01) return null;
      const on = i.tono === "ok";
      return (
        <div key={n} style={{
          display: "flex", alignItems: "center", gap: 12, background: on ? C.ok : C.accent, color: "#fff", borderRadius: 999,
          padding: "12px 26px", fontFamily: F.body, fontWeight: 700, fontSize: 26, boxShadow: "0 12px 30px rgba(11,18,32,0.22)",
          transform: `scale(${p})`, opacity: Math.min(1, p * 1.3), alignSelf: "flex-start",
        }}>
          {on ? <span style={{ fontFamily: F.display, fontWeight: 800 }}>✓</span> : null}
          {i.texto}
        </div>
      );
    })}
  </div>
);

/** Bajada al pie: una línea que agrega algo que el título no dice. */
export const Nota: React.FC<{ at?: number; tone?: "accent" | "muted" | "warn"; children: React.ReactNode }> = ({ at = 0.9, tone = "accent", children }) => {
  const p = useIn(at, 0.5);
  const color = tone === "warn" ? C.warn : tone === "muted" ? C.muted : C.accent2;
  const bg = tone === "warn" ? C.warnSoft : "#fff";
  return (
    <div style={{
      position: "absolute", left: 56, bottom: 40, background: bg, borderRadius: 14, padding: "12px 22px",
      fontFamily: F.body, fontWeight: 600, fontSize: 24, color, opacity: p, transform: `translateY(${(1 - p) * 12}px)`,
      border: `1px solid ${tone === "warn" ? "#f5c6c0" : C.line}`, boxShadow: shadowCard,
    }}>
      {children}
    </div>
  );
};
