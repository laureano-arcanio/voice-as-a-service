import { Badge, Group, Text } from '@mantine/core';
import type { ReactNode } from 'react';
import {
  CALL_MODE,
  CALL_VIA,
  CALL_STATUS,
  CALL_UNANSWERED,
  finishedLabel,
  isTeamInbound,
  isUnanswered,
  WORKFLOW_STATUS,
  type Label,
} from '@/lib/labels';

/** Valor faltante: raya en dimmed. */
export function Dash() {
  return (
    <Text span inherit c="dimmed">
      –
    </Text>
  );
}

/** En curso: pildora azul con el punto que pulsa. */
export function LiveBadge({ children }: { children: ReactNode }) {
  return (
    <Badge color="blue" leftSection={<span className="live-dot" aria-hidden />}>
      {children}
    </Badge>
  );
}

/** Punto de estado: el color no es el único aviso, `label` lo dice. */
export function StatusDot({ color, label }: { color: 'green' | 'yellow' | 'red'; label: string }) {
  return <span role="img" aria-label={label} className={`status-dot status-dot-${color}`} />;
}

function MappedBadge({ map, value }: { map: Record<string, Label>; value: string | null | undefined }) {
  if (!value) return <Dash />;
  const l = map[value] ?? { label: value, color: 'gray' };
  return <Badge color={l.color}>{l.label}</Badge>;
}

export function CallStatusBadge({
  status,
  endedReason,
}: {
  status: string | null | undefined;
  /** CallSummary.ended_reason: con `no_answer` o `busy` la fallida es "No atendida"; la finalizada dice quién cortó. */
  endedReason?: string | null;
}) {
  if (status === 'sonando' || status === 'en_curso')
    return <LiveBadge>{CALL_STATUS[status].label}</LiveBadge>;
  if (isUnanswered({ status, ended_reason: endedReason }))
    return <Badge color={CALL_UNANSWERED.color}>{CALL_UNANSWERED.label}</Badge>;
  if (status === 'finalizada')
    return <Badge color={CALL_STATUS.finalizada.color}>{finishedLabel(endedReason)}</Badge>;
  return <MappedBadge map={CALL_STATUS} value={status} />;
}

export function WorkflowBadge({ status }: { status: string | null | undefined }) {
  return <MappedBadge map={WORKFLOW_STATUS} value={status} />;
}

/** Por dónde entró la llamada (`via`): "WhatsApp (QR)". Sin `via` no muestra nada. */
export function ViaBadge({ via }: { via: string | null | undefined }) {
  if (!via) return null;
  const l = CALL_VIA[via] ?? { label: via, color: 'gray' };
  return <Badge color={l.color}>{l.label}</Badge>;
}

/** Modo de la llamada con el telefono al lado (o debajo, con `wrap`, si no entra). */
export function OriginBadge({
  mode,
  phone,
  answeredBy,
  via,
  wrap = false,
}: {
  mode: string | null | undefined;
  phone?: string | null;
  /** Quién atendió la entrante: con `team` es "Entrante del equipo". */
  answeredBy?: string | null;
  via?: string | null;
  wrap?: boolean;
}) {
  return (
    <Group gap={6} wrap={wrap ? 'wrap' : 'nowrap'}>
      {isTeamInbound({ mode, answered_by: answeredBy }) ? (
        <Badge color="gray">Entrante del equipo</Badge>
      ) : (
        <MappedBadge map={CALL_MODE} value={mode} />
      )}
      <ViaBadge via={via} />
      {phone && (
        <Text span c="dimmed" className="mono">
          {phone}
        </Text>
      )}
    </Group>
  );
}

/** Resultado de la conversacion: la etiqueta de plataforma ("Fuera de tema") o un id viejo de agente, tal cual. */
export function OutcomeBadge({ label }: { label: string | null | undefined }) {
  if (!label) return <Dash />;
  return <Badge color="gray">{label}</Badge>;
}

export function ActiveBadge({
  active,
  on = 'Activo',
  off = 'Inactivo',
}: {
  active: boolean;
  on?: string;
  off?: string;
}) {
  return <Badge color={active ? 'green' : 'gray'}>{active ? on : off}</Badge>;
}
