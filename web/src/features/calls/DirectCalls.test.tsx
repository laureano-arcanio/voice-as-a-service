import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { CallDetail, CallSummary } from '@/api/types';
import { CATALOG } from '@/components/variables/fixtures';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { CallDetailPage } from './CallDetailPage';
import { ConversationsPage } from './ConversationsPage';

// Conversaciones con llamadas directas (docs/features/EQUIPO_TELEFONIA.md).

const BASE: CallSummary = {
  id: 'cv-1',
  client_id: 'c-1',
  client_name: 'Acme',
  agent_id: 'ag-1',
  agent_name: 'Ventas',
  agent_version: 1,
  workflow_status: 'completed',
  created_at: '2026-10-27T12:00:00Z',
  contact_name: null,
  company: null,
  outcome: null,
  captured: 2,
  total: 3,
  mode: 'entrante',
  phone: '+5493515551234',
  status: 'finalizada',
  duration_seconds: 65,
  ended_reason: 'customer_hangup',
  latency_avg: null,
  user_id: null,
  user_name: null,
  answered_by: 'agent',
  opted_out_confirmed: false,
};
const AGENT_CALL: CallSummary = { ...BASE };
const DIRECT: CallSummary = {
  ...BASE,
  id: 'cv-2',
  agent_id: null,
  agent_name: null,
  agent_version: null,
  workflow_status: 'active',
  captured: 0,
  total: 0,
  mode: 'directa',
  user_id: 'u-1',
  user_name: 'Ana',
  answered_by: null,
};
const TEAM: CallSummary = {
  ...DIRECT,
  id: 'cv-3',
  mode: 'entrante',
  user_id: 'u-2',
  user_name: 'Pedro',
  answered_by: 'team',
};

const PLAN_DIRECT = {
  client_id: 'c-1',
  tier_name: 'Sucursal',
  free: false,
  features: { direct_calls: { enabled: true, reason: null } },
};
const PLAN_FREE = {
  client_id: 'c-1',
  tier_name: 'Free',
  free: true,
  features: { direct_calls: { enabled: false, reason: 'Está en los planes Mostrador, Sucursal y Red.' } },
};

function mockApi(routes: Record<string, () => Response>) {
  const urls: URL[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      urls.push(url);
      const route = routes[`${req.method} ${url.pathname}`];
      return route ? route() : jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
  return urls;
}

const listRoutes = (plan: object = PLAN_DIRECT) => ({
  'GET /api/v1/plan/features': () => jsonResponse(plan),
  'GET /api/v1/calls': () => jsonResponse({ items: [AGENT_CALL, DIRECT, TEAM], total: 3 }),
  'GET /api/v1/agents': () => jsonResponse([]),
  'GET /api/v1/campaigns': () => jsonResponse([]),
  'GET /api/v1/team/presence': () =>
    jsonResponse([
      { user_id: 'u-1', team_member_id: null, name: 'Ana', available: true, busy: false },
      { user_id: 'u-2', team_member_id: null, name: 'Pedro', available: false, busy: false },
    ]),
});

afterEach(() => vi.unstubAllGlobals());

describe('conversaciones: llamadas directas', () => {
  it('la tabla dice quién llamó o atendió y muestra el número y los datos extraídos', async () => {
    mockApi(listRoutes());
    renderWithProviders(<ConversationsPage />, { me: CLIENT_USER });
    expect(await screen.findByText('Llamó: Ana')).toBeInTheDocument();
    expect(screen.getByText('Atendió: Pedro')).toBeInTheDocument();
    const row = (name: RegExp) => screen.getByRole('row', { name });
    const table = screen.getByRole('table');
    // El número va en su columna.
    expect(within(row(/Llamó: Ana/)).getByText('+5493515551234')).toBeInTheDocument();
    // La del agente muestra los datos extraídos con el punto de "faltan datos".
    expect(within(row(/Ventas/)).getByText('2/3')).toBeInTheDocument();
    expect(within(row(/Ventas/)).getByRole('img', { name: 'Faltan datos por extraer' })).toBeInTheDocument();
    // La directa no tiene campos de análisis: raya y ningún círculo.
    expect(within(row(/Llamó: Ana/)).queryByText('0/0')).not.toBeInTheDocument();
    expect(within(row(/Llamó: Ana/)).queryByRole('img')).not.toBeInTheDocument();
    expect(within(row(/Llamó: Ana/)).getAllByText('–')).toHaveLength(2);
    // Ya no hay badges de origen ni resultado (el filtro de origen sigue en la barra).
    expect(within(table).queryByText('Directa')).not.toBeInTheDocument();
    expect(within(table).queryByText('Entrante del equipo')).not.toBeInTheDocument();
  });

  it('filtra por quién atendió y por usuario con los params de la API', async () => {
    const urls = mockApi(listRoutes());
    renderWithProviders(<ConversationsPage />, { me: CLIENT_USER });
    await screen.findByText('Llamó: Ana');

    await userEvent.click(screen.getByRole('textbox', { name: 'Atendió' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Atendió: Equipo', hidden: true }));
    await waitFor(() =>
      expect(urls.some((u) => u.pathname === '/api/v1/calls' && u.search.includes('answered_by=team'))).toBe(
        true,
      ),
    );

    await userEvent.click(screen.getByRole('textbox', { name: 'Usuario' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Pedro', hidden: true }));
    await waitFor(() =>
      expect(urls.some((u) => u.pathname === '/api/v1/calls' && u.search.includes('user_id=u-2'))).toBe(true),
    );

    await userEvent.click(screen.getByRole('textbox', { name: 'Origen' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Directa', hidden: true }));
    await waitFor(() =>
      expect(urls.some((u) => u.pathname === '/api/v1/calls' && u.search.includes('mode=directa'))).toBe(
        true,
      ),
    );
  });

  it('sin llamadas directas en el plan no hay filtros de equipo', async () => {
    mockApi(listRoutes(PLAN_FREE));
    renderWithProviders(<ConversationsPage />, { me: CLIENT_USER });
    await screen.findByRole('textbox', { name: 'Origen' });
    await waitFor(() => expect(screen.queryByRole('textbox', { name: 'Atendió' })).not.toBeInTheDocument());
    expect(screen.queryByRole('textbox', { name: 'Usuario' })).not.toBeInTheDocument();
  });
});

const DETAIL: CallDetail = {
  id: 'cv-2',
  client_id: 'c-1',
  client_name: 'Acme',
  agent_id: null,
  agent_name: null,
  agent_version: null,
  created_at: '2026-10-27T12:00:00Z',
  workflow_status: 'active',
  fields: [],
  outcome: null,
  messages: [
    { role: 'assistant', text: 'Hola, te llamo por el turno.', person: 'Ana', recording: 0 },
    { role: 'user', text: 'Hola, sí, decime.', recording: 1 },
  ],
  recordings: [0, 1],
  call: {
    mode: 'directa',
    phone: '+5493515551234',
    status: 'finalizada',
    client_number: '+541155550000',
    ended_reason: 'person_hangup',
    error: '',
    duration_seconds: 95,
    latency: null,
    created_at: '2026-10-27T12:00:00Z',
    started_at: '2026-10-27T12:00:05Z',
    ended_at: '2026-10-27T12:01:40Z',
    user_id: 'u-1',
    user_name: 'Ana',
    answered_by: null,
    opted_out_confirmed: true,
  },
};

function renderDetail(detail: CallDetail) {
  mockApi({
    'GET /api/v1/calls/cv-2': () => jsonResponse(detail),
    'GET /api/v1/variables/catalog': () => jsonResponse(CATALOG),
  });
  return renderWithProviders(<></>, {
    me: CLIENT_USER,
    path: '/calls/cv-2',
    routes: [{ path: '/calls/:id', element: <CallDetailPage /> }],
  });
}

describe('detalle de una llamada directa', () => {
  it('dice quién llamó, avisa la baja confirmada y rotula el chat sin agente', async () => {
    renderDetail(DETAIL);
    expect(await screen.findByText('Llamó')).toBeInTheDocument();
    expect(screen.getAllByText('Ana').length).toBeGreaterThan(0);
    expect(screen.getByText('Directa')).toBeInTheDocument();
    expect(screen.getByText('Contacto que pidió no recibir llamadas')).toBeInTheDocument();
    expect(screen.getByText(/lo confirmó Ana/)).toBeInTheDocument();
    // Sin agente no hay datos, resultado ni "Incompleto".
    expect(screen.queryByText('Agente')).not.toBeInTheDocument();
    expect(screen.queryByText('Datos obtenidos')).not.toBeInTheDocument();
    expect(screen.queryByText('Incompleto')).not.toBeInTheDocument();
    // El otro lado es el contacto, no "Interesado".
    expect(screen.getByText('Ana (equipo)')).toBeInTheDocument();
    expect(screen.getByText('Contacto', { selector: '.who' })).toBeInTheDocument();
    expect(screen.queryByText('Interesado')).not.toBeInTheDocument();
  });

  it('grabación completa: reproductor y descarga arriba de la transcripción, solo si hay', async () => {
    const { unmount } = renderDetail({ ...DETAIL, full_recording: true });
    const player = await screen.findByLabelText('Llamada completa');
    expect(player.tagName).toBe('AUDIO');
    expect(player).toHaveAttribute('src', '/api/v1/calls/cv-2/recording');
    const download = screen.getByRole('link', { name: 'Descargar' });
    expect(download).toHaveAttribute('href', '/api/v1/calls/cv-2/recording');
    expect(download).toHaveAttribute('download');
    unmount();
    renderDetail(DETAIL);
    expect(await screen.findByText('Llamó')).toBeInTheDocument();
    expect(screen.queryByLabelText('Llamada completa')).not.toBeInTheDocument();
  });

  it('entrante que atendió el equipo: "Atendió" y "Quien llamó"', async () => {
    renderDetail({
      ...DETAIL,
      call: {
        ...DETAIL.call!,
        mode: 'entrante',
        answered_by: 'team',
        user_name: 'Pedro',
        opted_out_confirmed: false,
      },
    });
    expect(await screen.findByText('Atendió')).toBeInTheDocument();
    expect(screen.getByText('Pedro')).toBeInTheDocument();
    expect(screen.getByText('Entrante del equipo')).toBeInTheDocument();
    expect(screen.getByText('Quien llamó', { selector: '.who' })).toBeInTheDocument();
    expect(screen.queryByText('Contacto que pidió no recibir llamadas')).not.toBeInTheDocument();
  });

  it('entrante del equipo que nadie atendió: "Nadie atendió", el respaldo y el contacto de la agenda', async () => {
    renderDetail({
      ...DETAIL,
      call: {
        ...DETAIL.call!,
        mode: 'entrante',
        answered_by: 'team',
        user_id: null,
        user_name: null,
        opted_out_confirmed: false,
        ended_reason: 'team_no_answer',
        contact_id: 'k2',
        contact_name: 'Luis Gómez',
        team: { answered: false, person: null, fallback: 'voicemail' },
      },
    });
    expect(await screen.findByText('Nadie atendió')).toBeInTheDocument();
    expect(screen.getByText('Tomó un mensaje')).toBeInTheDocument();
    expect(screen.queryByText('Atendió')).not.toBeInTheDocument();
    expect(screen.getByText('Luis Gómez')).toBeInTheDocument();
  });

  it('respaldo al agente: el agente y "Nadie atendió"', async () => {
    renderDetail({
      ...DETAIL,
      agent_id: 'ag-1',
      agent_name: 'Recepción',
      agent_version: 2,
      call: {
        ...DETAIL.call!,
        mode: 'entrante',
        answered_by: 'agent',
        user_id: null,
        user_name: null,
        opted_out_confirmed: false,
        team: { answered: false, person: null, fallback: 'agent' },
      },
    });
    expect(await screen.findByText('Nadie atendió')).toBeInTheDocument();
    expect(screen.getByText('Pasó al agente')).toBeInTheDocument();
    expect(screen.getByText('Recepción')).toBeInTheDocument();
  });

  it('entrante que atendió alguien en su celular sin usuario del panel', async () => {
    renderDetail({
      ...DETAIL,
      call: {
        ...DETAIL.call!,
        mode: 'entrante',
        answered_by: 'team',
        user_id: null,
        user_name: null,
        opted_out_confirmed: false,
        team: { answered: true, person: 'Juan', fallback: null },
      },
    });
    expect(await screen.findByText('Atendió')).toBeInTheDocument();
    expect(screen.getByText('Juan')).toBeInTheDocument();
  });

  it('una llamada con agente sigue como antes', async () => {
    renderDetail({
      ...DETAIL,
      agent_id: 'ag-1',
      agent_name: 'Ventas',
      agent_version: 2,
      workflow_status: 'completed',
      call: { ...DETAIL.call!, mode: 'entrante', answered_by: 'agent', user_id: null, user_name: null },
      messages: [{ role: 'user', text: 'Hola' }],
    });
    expect(await screen.findByText('Datos obtenidos')).toBeInTheDocument();
    expect(screen.getByText('Ventas')).toBeInTheDocument();
    expect(screen.getByText('Interesado')).toBeInTheDocument();
  });
});

describe('detalle de una conversación con agente: resumen y variables', () => {
  const AGENT: CallDetail = {
    ...DETAIL,
    agent_id: 'ag-1',
    agent_name: 'Cobranzas',
    agent_version: 3,
    workflow_status: 'completed',
    summary: 'La persona confirmó la deuda y pidió pagar el viernes.',
    fields: [
      { name: 'acuerdo', label: 'Acuerdo de pago', description: '', value: 'viernes' },
      { name: 'monto', label: 'Monto', description: '', value: null },
    ],
    variables: [
      { name: 'deuda', value: '125000', source: 'request' },
      { name: 'token_crm', value: '•••', source: 'tool:consultar_deuda', hidden: true },
      { name: 'nota', value: 'Pidió cuotas', source: 'pre_call:consultar_deuda' },
      { name: 'call.phone', value: '+5493515551234', source: 'system' },
    ],
    model_tools: [
      { name: 'end_call', origin: 'platform', description: 'Termina la llamada.', parameters: { type: 'object' } },
      { name: 'consultar_deuda', origin: 'client', description: 'Busca la deuda.', parameters: { type: 'object' } },
    ],
    system_prompt:
      'Estás en una llamada telefónica.\n\n# Identidad\nSos Sofía, de Cobranzas.\n\n# Objetivo\nCobrar la deuda de 125000.',
    call: { ...DETAIL.call!, mode: 'saliente', answered_by: 'agent', user_id: null, user_name: null },
    messages: [{ role: 'assistant', text: 'Hola, te llamo de Cobranzas.' }],
  };

  it('muestra el resumen arriba, la variable oculta enmascarada y la fuente en palabras', async () => {
    renderDetail(AGENT);
    expect(await screen.findByText('Resumen')).toBeInTheDocument();
    expect(screen.getByText(/confirmó la deuda/)).toBeInTheDocument();
    expect(screen.getByText('Variables')).toBeInTheDocument();
    const row = (name: string) =>
      screen.getAllByRole('row').find((r) => within(r).queryByText(name, { exact: true })) as HTMLElement;
    expect(within(row('deuda')).getByText('125000')).toBeInTheDocument();
    expect(within(row('deuda')).getByText('pedido de la llamada')).toBeInTheDocument();
    expect(within(row('token_crm')).getByText('•••')).toBeInTheDocument();
    expect(within(row('token_crm')).getByText('herramienta (consultar_deuda)')).toBeInTheDocument();
    expect(within(row('nota')).getByText('pre-call (consultar_deuda)')).toBeInTheDocument();
    expect(within(row('call.phone')).getByText('del sistema')).toBeInTheDocument();
    // Los datos no dicen "Pendiente" ni "Opcional"; el que tiene valor, "Obtenido".
    expect(screen.queryByText('Pendiente')).not.toBeInTheDocument();
    expect(screen.queryByText('Opcional')).not.toBeInTheDocument();
    expect(within(screen.getByRole('row', { name: /Monto/ })).queryByText('Obtenido')).not.toBeInTheDocument();
    expect(screen.getAllByText('Obtenido')).toHaveLength(1);
    expect(screen.getByText('1 de 2')).toBeInTheDocument();
  });

  it('una conversación vieja sin variables no muestra la tabla', async () => {
    const { variables: _omit, ...old } = AGENT;
    renderDetail(old);
    await screen.findByText('Resumen');
    expect(screen.queryByText('Variables')).not.toBeInTheDocument();
  });

  it('con solo variables del sistema tampoco muestra la tabla; con una de usuario, sí', async () => {
    const system = [
      { name: 'call.id', value: 'cv-2', source: 'system' },
      { name: 'channel', value: 'voice', source: 'system' },
      { name: 'today', value: 'viernes 2026-11-13', source: 'system' },
    ];
    const { unmount } = renderDetail({ ...AGENT, variables: system });
    await screen.findByText('Resumen');
    expect(screen.queryByText('Variables')).not.toBeInTheDocument();
    unmount();
    renderDetail({ ...AGENT, variables: [...system, { name: 'deuda', value: '1', source: 'request' }] });
    expect(await screen.findByText('Variables')).toBeInTheDocument();
  });

  it('muestra el prompt, las herramientas y el protocolo en un desplegable y no aparece si la conversación no lo tiene', async () => {
    const { unmount } = renderDetail(AGENT);
    await screen.findByText('Resumen');
    await userEvent.click(screen.getByRole('button', { name: 'Lo que recibe el modelo' }));
    expect(await screen.findByText(/Sos Sofía, de Cobranzas/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText(/Sos Sofía, de Cobranzas/)).toBeVisible());
    expect(screen.getByText(/Cobrar la deuda de 125000/)).toBeVisible();
    expect(screen.getByText('Herramientas del último turno')).toBeInTheDocument();
    expect(screen.getByText('end_call')).toBeInTheDocument();
    expect(screen.getByText('Plataforma')).toBeInTheDocument();
    expect(screen.getByText('consultar_deuda')).toBeInTheDocument();
    expect(screen.getByText('Tuya')).toBeInTheDocument();
    // Llamada: el protocolo de WhatsApp no se muestra.
    expect(screen.queryByText('[nota de voz transcripta]')).not.toBeInTheDocument();
    unmount();

    const { system_prompt: _omit, ...old } = AGENT;
    renderDetail(old);
    await screen.findByText('Resumen');
    expect(screen.queryByRole('button', { name: 'Lo que recibe el modelo' })).not.toBeInTheDocument();
  });
});
