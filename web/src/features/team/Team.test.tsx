import { screen, waitFor, within } from '@testing-library/react';
import { notifications } from '@mantine/notifications';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { HandoffArea, PhoneNumber, TeamMember } from '@/api/types';
import { CATALOG } from '@/components/variables/fixtures';
import { EditNumberModal } from '@/features/numbers/EditNumberModal';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { scheduleError, toDraft, toSchedule } from './schedule';
import { TeamPage } from './TeamPage';
import { MemberModal } from './MemberModal';

const ANA: TeamMember = {
  id: 'm1',
  client_id: 'c-1',
  name: 'Ana Pérez',
  phone: '+5493515551234',
  user_id: null,
  active: true,
  whatsapp_notify: false,
  created_at: '2026-10-20T12:00:00Z',
};
const LUIS: TeamMember = {
  ...ANA,
  id: 'm2',
  name: 'Luis Gómez',
  phone: null,
  active: false,
};

const VENTAS: HandoffArea = {
  id: 'a1',
  client_id: 'c-1',
  name: 'Ventas',
  description: 'Precios y presupuestos',
  active: true,
  member_ids: ['m1'],
  strategy: 'sequential',
  ring_seconds: 20,
  schedule: { tz: 'America/Argentina/Buenos_Aires', week: { mon: [['09:00', '18:00']] }, closed: [] },
  schedule_text: 'los lunes de 09:00 a 18:00',
  open_now: false,
  fallback: 'take_message',
  on_person_hangup: 'resume',
  return_digits: '2',
  messages: { transfer: 'Ya te paso con Ventas.' },
  after_hours_area_id: null,
  no_answer_area_id: null,
  no_answer_member_id: null,
  delivery: 'call',
  connect_on_answer: false,
  whatsapp: null,
  used_by: { agents: [], phone_numbers: [], whatsapp_accounts: [] },
  created_at: '2026-10-20T12:00:00Z',
};
const POSVENTA: HandoffArea = {
  ...VENTAS,
  id: 'a2',
  name: 'Posventa',
  description: '',
  member_ids: [],
  schedule: null,
  schedule_text: 'todos los días a toda hora',
  open_now: true,
  messages: {},
};

const DEFAULTS = {
  messages: {
    transfer: 'Te paso con {{area}}, un momento por favor.',
    whisper: 'Derivación de {{area}}: {{resumen}}. Marcá 1 para atender.',
    no_answer: 'No pude comunicarte con {{area}} en este momento.',
    busy: 'En este momento {{area}} está ocupado.',
    after_hours: '{{area}} atiende {{horario}}. Te tomo el mensaje y te contactan.',
    resume: '¿Te puedo ayudar con algo más?',
    goodbye: 'Gracias por comunicarte, que tengas un buen día.',
    notified: 'Ya le avisé a {{area}}. Te van a contactar.',
    accepted: '{{persona}} recibió tu pedido y te va a contactar.',
    relay_failed: 'No pude hacerle llegar tu mensaje a {{persona}}.',
    operator_ack: 'Recibido. Estamos confirmando.',
    operator_contact: 'Contacto: {{nombre}}, {{cliente}}.',
    post_call_failed: 'No se pudo confirmar el registro.',
    tap_wait: 'Estamos confirmando.',
    tap_taken: 'Ya la tomó {{persona}}.',
    tap_closed: 'Esta solicitud ya se cerró.',
  },
  variables: ['area', 'persona', 'cliente', 'resumen', 'horario', 'nombre'],
  pre_accept_messages: ['operator_ack', 'tap_wait', 'tap_taken', 'tap_closed'],
  pre_accept_variables: ['area', 'persona', 'horario'],
  team_texts: {
    aviso: 'Aviso de {{area}}: {{resumen}}. Contacto: {{cliente}}.',
    rotacion:
      'Derivación de {{area}}: {{resumen}}. Contacto: {{cliente}}. Respondé este mensaje para tomarlo.',
    llamada: 'Llamada en curso para {{area}}: {{resumen}}. Contacto: {{cliente}}.',
    aceptar:
      'Contacto: {{nombre}}, {{cliente}}. Motivo: {{resumen}}. Ya podés responderle desde tu WhatsApp.',
  },
};

interface Seen {
  method: string;
  path: string;
  search: string;
  body?: unknown;
}

function mockApi(extra: Record<string, () => Response> = {}) {
  const routes: Record<string, () => Response> = {
    'GET /api/v1/team': () => jsonResponse([ANA, LUIS]),
    'GET /api/v1/handoff-areas': () => jsonResponse([VENTAS, POSVENTA]),
    'GET /api/v1/handoff-areas/defaults': () => jsonResponse(DEFAULTS),
    'GET /api/v1/variables/catalog': () => jsonResponse(CATALOG),
    'GET /api/v1/agents': () => jsonResponse([]),
    'GET /api/v1/clients/c-1/tools': () => jsonResponse([]),
    'GET /api/v1/clients': () => jsonResponse([{ id: 'c-1', name: 'Acme' }]),
    ...extra,
  };
  const calls: Seen[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      const body =
        req.method === 'GET'
          ? undefined
          : await req
              .clone()
              .json()
              .catch(() => undefined);
      calls.push({ method: req.method, path: url.pathname, search: url.search, body });
      const route = routes[`${req.method} ${url.pathname}`];
      return route ? route() : jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
  return calls;
}

const sent = (calls: Seen[], method: string, path: string) =>
  calls.find((c) => c.method === method && c.path === path)?.body;

afterEach(() => vi.unstubAllGlobals());

describe('equipo: horario', () => {
  it('sin horario atiende siempre y manda null', () => {
    const d = toDraft(null);
    expect(d.always).toBe(true);
    expect(toSchedule(d)).toBeNull();
    expect(toSchedule({ ...d, always: false })).toEqual({
      tz: 'America/Argentina/Buenos_Aires',
      week: {
        mon: [['09:00', '18:00']],
        tue: [['09:00', '18:00']],
        wed: [['09:00', '18:00']],
        thu: [['09:00', '18:00']],
        fri: [['09:00', '18:00']],
      },
      closed: [],
    });
  });

  it('valida franjas incompletas, al revés y superpuestas', () => {
    const d = { ...toDraft(null), always: false };
    expect(scheduleError(d)).toBeNull();
    expect(scheduleError({ ...d, week: { ...d.week, mon: [['18:00', '09:00']] } })).toMatch(
      /18:00 tiene que ser antes que 09:00/,
    );
    expect(
      scheduleError({
        ...d,
        week: {
          ...d.week,
          mon: [
            ['09:00', '13:00'],
            ['12:00', '18:00'],
          ],
        },
      }),
    ).toMatch(/superpuestas/);
    expect(scheduleError({ ...d, week: { ...d.week, tue: [['09:00', '']] } })).toMatch(/Completá/);
    const empty = Object.fromEntries(Object.keys(d.week).map((k) => [k, []])) as unknown as typeof d.week;
    expect(scheduleError({ ...d, week: empty })).toMatch(/al menos una franja/);
  });
});

const PRESENCE = [
  { user_id: 'u-1', team_member_id: 'm1', name: 'Ana Pérez', available: true, busy: false },
  { user_id: 'u-2', team_member_id: null, name: 'Marcos', available: false, busy: false },
  { user_id: 'u-3', team_member_id: 'm2', name: 'Luis Gómez', available: true, busy: true },
];

describe('equipo: pantalla', () => {
  it('muestra si cada persona con usuario del panel está disponible', async () => {
    mockApi({
      'GET /api/v1/plan/features': () =>
        jsonResponse({
          client_id: 'c-1',
          tier_name: 'Sucursal',
          free: false,
          features: { team: { enabled: true }, direct_calls: { enabled: true } },
        }),
      'GET /api/v1/team': () =>
        jsonResponse([
          { ...ANA, user_id: 'u-1' },
          { ...LUIS, user_id: 'u-3' },
          { ...ANA, id: 'm3', name: 'Marta Ruiz', user_id: 'u-4' },
          { ...ANA, id: 'm4', name: 'Sin Usuario', user_id: null },
        ]),
      'GET /api/v1/team/presence': () =>
        jsonResponse([
          ...PRESENCE,
          { user_id: 'u-4', team_member_id: 'm3', name: 'Marta Ruiz', available: false, busy: false },
        ]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    const ana = await screen.findByRole('row', { name: /^Ana Pérez/ });
    expect(await within(ana).findByText('Disponible')).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /^Luis Gómez/ })).getByText('En una llamada'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /^Marta Ruiz/ })).getByText('No disponible'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /^Sin Usuario/ })).queryByText(/Disponible/),
    ).not.toBeInTheDocument();
  });

  it('sin llamadas directas en el plan no pide la presencia ni muestra la columna', async () => {
    const calls = mockApi({
      'GET /api/v1/plan/features': () =>
        jsonResponse({
          client_id: 'c-1',
          tier_name: 'Free',
          free: true,
          features: {
            team: { enabled: true, reason: null },
            direct_calls: { enabled: false, reason: 'Está en los planes Mostrador, Sucursal y Red.' },
          },
        }),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await screen.findByRole('row', { name: /^Ana Pérez/ });
    expect(screen.queryByRole('columnheader', { name: 'En el panel' })).not.toBeInTheDocument();
    expect(calls.some((c) => c.path === '/api/v1/team/presence')).toBe(false);
  });

  it('cliente: personas y áreas con su horario y estado', async () => {
    mockApi();
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    const ana = await screen.findByRole('row', { name: /^Ana Pérez/ });
    expect(within(ana).getByText('Activa')).toBeInTheDocument();
    const luis = screen.getByRole('row', { name: /^Luis Gómez/ });
    expect(within(luis).getByText('Inactiva')).toBeInTheDocument();
    const ventas = await screen.findByRole('row', { name: /Ventas/ });
    expect(within(ventas).getByText('Los lunes de 09:00 a 18:00')).toBeInTheDocument();
    expect(within(ventas).getByText('Fuera de horario')).toBeInTheDocument();
    expect(within(ventas).getByText('Ana Pérez')).toBeInTheDocument();
    const posventa = screen.getByRole('row', { name: /Posventa/ });
    expect(within(posventa).getByText('Atiende ahora')).toBeInTheDocument();
    expect(within(posventa).getByText('Todos los días a toda hora')).toBeInTheDocument();
    expect(screen.queryByRole('columnheader', { name: 'Cliente' })).not.toBeInTheDocument();
  });

  it('vacío: explica qué cargar', async () => {
    mockApi({
      'GET /api/v1/team': () => jsonResponse([]),
      'GET /api/v1/handoff-areas': () => jsonResponse([]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    expect(await screen.findByText(/Todavía no hay personas en el equipo/)).toBeInTheDocument();
    expect(await screen.findByText(/Todavía no hay áreas/)).toBeInTheDocument();
  });
});

describe('equipo: un Usuario no edita', () => {
  it('no ve los botones de agregar, editar ni borrar', async () => {
    mockApi();
    renderWithProviders(<TeamPage />, { me: { ...CLIENT_USER, client_role: 'user' } });
    expect(await screen.findByRole('columnheader', { name: 'Acceso al panel' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Agregar persona/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Editar a Ana Pérez' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Borrar a Ana Pérez' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Teléfono IP de Ana Pérez' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Crear área/ })).not.toBeInTheDocument();
  });
});

describe('equipo: personas', () => {
  it('pide teléfono o acceso al panel y crea', async () => {
    const calls = mockApi({ 'POST /api/v1/team': () => jsonResponse(ANA, 201) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Agregar persona/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva persona del equipo' });
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Ana Pérez');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar persona' }));
    expect(
      await within(dialog).findByText('Cargá un teléfono, un teléfono IP o dale acceso al panel'),
    ).toBeInTheDocument();
    await userEvent.type(within(dialog).getByLabelText('Teléfono'), '351 555-1234');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar persona' }));
    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/team')).toBeDefined());
    expect(sent(calls, 'POST', '/api/v1/team')).toEqual({
      name: 'Ana Pérez',
      phone: '351 555-1234',
      active: true,
      whatsapp_notify: false,
    });
  });

  it('da acceso al panel con email y rol', async () => {
    const calls = mockApi({
      'POST /api/v1/team': () =>
        jsonResponse(
          { ...ANA, email: 'sara@acme.com', user_id: 'u-2', role: 'user', panel_access: true },
          201,
        ),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Agregar persona/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva persona del equipo' });
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Sara');
    await userEvent.click(within(dialog).getByRole('switch', { name: /Acceso al panel/ }));
    await userEvent.type(within(dialog).getByLabelText('Email'), 'sara@acme.com');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar persona' }));
    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/team')).toBeDefined());
    expect(sent(calls, 'POST', '/api/v1/team')).toMatchObject({
      name: 'Sara',
      phone: null,
      email: 'sara@acme.com',
      role: 'user',
    });
  });

  it('al editar un usuario, el email es de solo lectura y se cambian el rol y el acceso', async () => {
    const person = {
      ...ANA,
      user_id: 'u-1',
      email: 'ana@acme.com',
      role: 'admin' as const,
      panel_access: true,
    };
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([person]),
      'PATCH /api/v1/team/m1': () => jsonResponse({ ...person, role: 'user', panel_access: false }),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    expect(within(dialog).getByLabelText('Email')).toHaveValue('ana@acme.com');
    expect(within(dialog).getByLabelText('Email')).toBeDisabled();
    await userEvent.click(within(dialog).getByText('Usuario'));
    await userEvent.click(within(dialog).getByRole('switch', { name: /Acceso al panel/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/team/m1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/team/m1')).toMatchObject({ role: 'user', panel_access: false });
  });

  it('reenvía la invitación de quien nunca entró', async () => {
    const person = {
      ...ANA,
      user_id: 'u-1',
      email: 'ana@acme.com',
      role: 'admin' as const,
      panel_access: true,
    };
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([person]),
      'POST /api/v1/team/m1/invite': () =>
        jsonResponse({ email: 'ana@acme.com', status: 'disabled', error: null }),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Reenviar invitación' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/team/m1/invite')).toBe(true),
    );
  });

  it('no deja quitarse el acceso a uno mismo', async () => {
    const person = {
      ...ANA,
      user_id: 'u-client',
      email: 'ana@acme.com',
      role: 'admin' as const,
      panel_access: true,
    };
    mockApi({ 'GET /api/v1/team': () => jsonResponse([person]) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    expect(within(dialog).getByRole('switch', { name: /Acceso al panel/ })).toBeDisabled();
  });

  it('borra con confirmación y avisa de qué áreas sale', async () => {
    const calls = mockApi({ 'DELETE /api/v1/team/m1': () => new Response(null, { status: 204 }) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Borrar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: /Borrar a Ana Pérez/ });
    expect(within(dialog).getByText(/Sale del área Ventas/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/team/m1')).toBe(true),
    );
  });
});

describe('equipo: áreas', () => {
  it('crea un área con personas en orden, horario y un mensaje propio', async () => {
    const calls = mockApi({ 'POST /api/v1/handoff-areas': () => jsonResponse(VENTAS, 201) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Crear área/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva área' });
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Ventas');
    await userEvent.type(within(dialog).getByLabelText(/Qué atiende/), 'Precios');

    const add = within(dialog).getByRole('textbox', { name: 'Agregar persona al área' });
    await userEvent.click(add);
    await userEvent.click(await screen.findByRole('option', { name: 'Ana Pérez', hidden: true }));
    await userEvent.click(add);
    await userEvent.click(await screen.findByRole('option', { name: 'Luis Gómez', hidden: true }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Subir a Luis Gómez' }));
    expect(within(dialog).getByText('Sin teléfono')).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole('switch', { name: /Atiende siempre/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Quitar franja 1 del viernes' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar franja el sábado' }));

    const transfer = within(dialog).getByLabelText('Antes de transferir');
    expect(transfer).toHaveAttribute('placeholder', DEFAULTS.messages.transfer);
    await userEvent.type(transfer, 'Ya te paso.');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear área' }));

    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/handoff-areas')).toBeDefined());
    expect(sent(calls, 'POST', '/api/v1/handoff-areas')).toEqual({
      name: 'Ventas',
      description: 'Precios',
      active: true,
      member_ids: ['m2', 'm1'],
      strategy: 'sequential',
      ring_seconds: 20,
      schedule: {
        tz: 'America/Argentina/Buenos_Aires',
        week: {
          mon: [['09:00', '18:00']],
          tue: [['09:00', '18:00']],
          wed: [['09:00', '18:00']],
          thu: [['09:00', '18:00']],
          sat: [['09:00', '18:00']],
        },
        closed: [],
      },
      on_person_hangup: 'resume',
      return_digits: '2',
      connect_on_answer: false,
      messages: { transfer: 'Ya te paso.' },
      delivery: 'call',
      after_hours_area_id: null,
      no_answer_area_id: null,
      no_answer_member_id: null,
      whatsapp: null,
    });
  });

  it('edita: vuelve un mensaje al default, atiende siempre y se despide al cortar', async () => {
    const calls = mockApi({ 'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(VENTAS) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    expect(within(dialog).getByLabelText('Antes de transferir')).toHaveValue('Ya te paso con Ventas.');
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Volver al default: Antes de transferir' }),
    );
    expect(within(dialog).getByLabelText('Antes de transferir')).toHaveValue('');
    await userEvent.click(within(dialog).getByRole('switch', { name: /Atiende siempre/ }));
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Se despide y corta' }));
    expect(within(dialog).getByLabelText(/Despedida/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      schedule: null,
      on_person_hangup: 'end',
      messages: {},
      member_ids: ['m1'],
    });
  });

  it('los mensajes del área ofrecen las variables de derivación al tipear {{', async () => {
    mockApi();
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    const transfer = within(dialog).getByLabelText('Antes de transferir');
    await userEvent.click(transfer);
    await userEvent.type(transfer, '{{{{');
    await waitFor(() => {
      const names = screen
        .queryAllByRole('option', { hidden: true })
        .map((o) => o.querySelector('p')?.textContent);
      expect(names).toContain('persona');
      expect(names).toContain('resumen');
    });
  });

  it('la tecla de vuelta no puede ser 1 ni llevar *', async () => {
    const calls = mockApi();
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Posventa' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Posventa' });
    const digits = within(dialog).getByLabelText(/Tecla para devolverle la llamada a la IA/);
    await userEvent.clear(digits);
    await userEvent.type(digits, '1');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(dialog).findByText(/El 1 es para atender/)).toBeInTheDocument();
    await userEvent.clear(digits);
    await userEvent.type(digits, '*2');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(dialog).findByText(/sin \*/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  it('borra un área con confirmación', async () => {
    const calls = mockApi({ 'DELETE /api/v1/handoff-areas/a2': () => new Response(null, { status: 204 }) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Borrar el área Posventa' }));
    const dialog = await screen.findByRole('dialog', { name: /Borrar el área Posventa/ });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/handoff-areas/a2')).toBe(true),
    );
  });
});

// ---------- WhatsApp: personas, rutas y avisos ----------

const ACCOUNT = {
  id: 'wa1',
  client_id: 'c-1',
  agent_id: 'ag-1',
  phone_number_id: '111',
  waba_id: '222',
  display_phone_number: '+54 9 351 555-0000',
  name: 'Guardia',
  active: true,
  status: 'connected',
};

const QR_ACCOUNT = {
  ...ACCOUNT,
  id: 'wa-qr',
  phone_number_id: `qr${'a'.repeat(30)}`,
  waba_id: '',
  display_phone_number: '+54 9 351 555-1111',
  name: 'Ventas QR',
  has_token: false,
  source: 'qr',
};

const tpl = (name: string, body: string, buttons?: { type: string; text: string }[]) => ({
  id: `t-${name}`,
  name,
  language: 'es_AR',
  category: 'UTILITY',
  status: 'APPROVED',
  components: [{ type: 'BODY', text: body }, ...(buttons ? [{ type: 'BUTTONS', buttons }] : [])],
});

const TEMPLATES = [
  tpl('equipo_rotacion', 'Hay un pedido urgente en {{1}}. Tocá Aceptar.', [
    { type: 'QUICK_REPLY', text: 'Aceptar' },
  ]),
  tpl('equipo_llamada', 'Te estamos llamando por {{1}}.'),
  tpl('equipo_consulta', 'Nuevo pedido en {{1}}. Persona: {{2}}, teléfono {{3}}.'),
  { ...tpl('en_revision', 'Texto {{1}}'), status: 'PENDING' },
];

/** Una herramienta del cliente con sus `assign`, como la devuelve `GET /clients/{id}/tools`. */
const clientTool = (slug: string, vars: string[]) => ({
  id: `t-${slug}`,
  slug,
  type: 'http',
  definition: { assign: vars.map((v) => ({ var: v, path: 'data.x' })) },
  revision: 1,
  secrets: [],
  llm_tool: null,
  used_by: [],
  last_test_at: null,
  last_test_ok: null,
  last_test_detail: '',
  created_at: '2026-10-20T12:00:00Z',
  updated_at: '2026-10-20T12:00:00Z',
});

const AGENT = { id: 'ag-1', name: 'Agente de Ventas' };
const AGENT_DEFINITION = {
  workflows: { pre_call: { tool: 'nota_previa' }, post_call: { tool: 'cerrar' } },
  tools: [{ tool: 'buscar_pedido' }],
  variables: [{ name: 'deuda', description: 'Lo que debe' }],
};

const PLAN_WA = (enabled: boolean) => () =>
  jsonResponse({
    client_id: 'c-1',
    tier_name: 'Sucursal',
    free: false,
    features: {
      team: { enabled: true },
      whatsapp: { enabled, reason: enabled ? null : 'Está en Mostrador.' },
    },
  });

const waRoutes = () => ({
  'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT]),
  'GET /api/v1/whatsapp/accounts/wa1/templates': () => jsonResponse(TEMPLATES),
});

/** Elige una opción de un selector de Mantine por su rótulo (los dropdowns cerrados siguen en el DOM). */
async function choose(dialog: HTMLElement, label: RegExp | string, option: RegExp | string) {
  await userEvent.click(within(dialog).getByRole('textbox', { name: label }));
  const list = screen.getByRole('listbox', { name: label, hidden: true });
  await userEvent.click(await within(list).findByRole('option', { name: option, hidden: true }));
}

describe('equipo: Recibe WhatsApp', () => {
  it('sin teléfono el interruptor está deshabilitado y no se manda prendido', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([ANA, { ...LUIS, user_id: 'u-2' }]),
      'GET /api/v1/team/presence': () => jsonResponse(PRESENCE),
      'PATCH /api/v1/team/m2': () => jsonResponse({ ...LUIS, whatsapp_notify: false }),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Luis Gómez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Luis Gómez' });
    expect(within(dialog).getByRole('switch', { name: /Recibe WhatsApp/ })).toBeDisabled();
    expect(within(dialog).getByText(/Cargá un teléfono para poder avisarle/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/team/m2')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/team/m2')).toMatchObject({ whatsapp_notify: false });
  });

  it('con teléfono lo prende, se guarda, y al reabrir sigue prendido', async () => {
    let ana = ANA;
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([ana, LUIS]),
      'PATCH /api/v1/team/m1': () => {
        ana = { ...ANA, whatsapp_notify: true };
        return jsonResponse(ana);
      },
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    let dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    const toggle = within(dialog).getByRole('switch', { name: /Recibe WhatsApp/ });
    expect(toggle).toBeEnabled();
    expect(toggle).not.toBeChecked();
    await userEvent.click(toggle);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/team/m1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/team/m1')).toMatchObject({ whatsapp_notify: true });

    expect(await screen.findByText('Recibe WhatsApp')).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Editar a Ana Pérez' }));
    dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    expect(within(dialog).getByRole('switch', { name: /Recibe WhatsApp/ })).toBeChecked();
  });

  it('si se borra el teléfono, el interruptor se apaga y no se manda prendido', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([{ ...ANA, whatsapp_notify: true, user_id: 'u-1' }, LUIS]),
      'GET /api/v1/team/presence': () => jsonResponse(PRESENCE),
      'PATCH /api/v1/team/m1': () => jsonResponse(ANA),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    await userEvent.clear(within(dialog).getByLabelText('Teléfono'));
    expect(within(dialog).getByRole('switch', { name: /Recibe WhatsApp/ })).not.toBeChecked();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/team/m1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/team/m1')).toMatchObject({ phone: null, whatsapp_notify: false });
  });
});

// ---------- Conectar al atender: una centralita o IVR contesta y el pasajero marca el interno ----------

describe('equipo: conectar al atender', () => {
  it('prende el switch, lo guarda, la fila lo dice y al reabrir sigue prendido', async () => {
    let ventas = VENTAS;
    const calls = mockApi({
      'GET /api/v1/handoff-areas': () => jsonResponse([ventas, POSVENTA]),
      'PATCH /api/v1/handoff-areas/a1': () => {
        ventas = { ...VENTAS, connect_on_answer: true };
        return jsonResponse(ventas);
      },
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    let dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    const toggle = within(dialog).getByRole('switch', { name: /Conectar al atender/ });
    expect(toggle).not.toBeChecked();
    // La ayuda dice qué saltea, los minutos de la cola y el riesgo del *.
    expect(within(dialog).getByText(/centralita o IVR/)).toBeInTheDocument();
    expect(within(dialog).getByText(/consume minutos/)).toBeInTheDocument();
    expect(within(dialog).getByText(/El \* que marque el pasajero/)).toBeInTheDocument();

    await userEvent.click(toggle);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({ connect_on_answer: true });

    const row = await screen.findByRole('row', { name: /^Ventas/ });
    expect(within(row).getByText(/conecta al atender/)).toBeInTheDocument();

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await userEvent.click(screen.getByRole('button', { name: 'Editar el área Ventas' }));
    dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    expect(within(dialog).getByRole('switch', { name: /Conectar al atender/ })).toBeChecked();
  });

  it('un área que solo avisa por WhatsApp no lo muestra', async () => {
    mockApi();
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    expect(within(dialog).getByRole('switch', { name: /Conectar al atender/ })).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    expect(within(dialog).queryByRole('switch', { name: /Conectar al atender/ })).not.toBeInTheDocument();
  });

  it('un área que conecta y pasa a solo aviso se guarda sin conectar al atender', async () => {
    // Lo guardado puede ser un área de llamada con WhatsApp de texto: al pasarla a aviso, la API rechaza la
    // opción prendida, así que se manda apagada.
    const conAviso = {
      ...VENTAS,
      connect_on_answer: true,
      whatsapp: {
        account_id: 'wa1',
        template: { name: 'equipo_rotacion', language: 'es_AR', params: ['area'] },
        wait_seconds: 90,
      },
    };
    const calls = mockApi({
      ...waRoutes(),
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/handoff-areas': () => jsonResponse([conAviso, POSVENTA]),
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(conAviso),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    expect(within(dialog).getByRole('switch', { name: /Conectar al atender/ })).toBeChecked();
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    expect(within(dialog).queryByRole('switch', { name: /Conectar al atender/ })).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      delivery: 'whatsapp',
      connect_on_answer: false,
    });
  });

  it('sin persona de «si nadie atiende» oculta el aviso a la persona y conserva lo guardado', async () => {
    const withWhisper = { ...VENTAS, messages: { whisper: 'Derivación de {{area}}: {{resumen}}' } };
    const calls = mockApi({
      'GET /api/v1/handoff-areas': () => jsonResponse([withWhisper, POSVENTA]),
      'GET /api/v1/team': () =>
        jsonResponse([ANA, LUIS, { ...ANA, id: 'm3', name: 'Marta Sosa', phone: '+5493515550000' }]),
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(withWhisper),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    const whisper = 'Aviso a la persona del equipo';
    expect(within(dialog).getByLabelText(whisper)).toHaveValue('Derivación de {{area}}: {{resumen}}');

    await userEvent.click(within(dialog).getByRole('switch', { name: /Conectar al atender/ }));
    expect(within(dialog).queryByLabelText(whisper)).not.toBeInTheDocument();

    // La persona de respaldo es una persona y sí recibe el aviso: vuelve a mostrarse.
    await choose(dialog, 'Si nadie atiende', 'Una persona');
    await choose(dialog, 'Persona', /Marta Sosa/);
    expect(await within(dialog).findByLabelText(whisper)).toHaveValue('Derivación de {{area}}: {{resumen}}');

    // Vuelve a ocultarse, y lo guardado se manda igual (no se pierde por no verse).
    await choose(dialog, 'Si nadie atiende', 'El agente toma el mensaje');
    expect(within(dialog).queryByLabelText(whisper)).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      connect_on_answer: true,
      messages: { whisper: 'Derivación de {{area}}: {{resumen}}' },
    });
  });
});

describe('equipo: áreas con rutas y WhatsApp', () => {
  it('elige a qué área pasa fuera de horario y si nadie acepta, sin ofrecerse a sí misma', async () => {
    const calls = mockApi({ 'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(VENTAS) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    const list = screen.getByRole('listbox', { name: /Fuera de horario, pasa a/, hidden: true });
    expect(within(list).queryByRole('option', { name: 'Ventas', hidden: true })).not.toBeInTheDocument();
    await choose(dialog, /Fuera de horario, pasa a/, 'Posventa');
    await choose(dialog, 'Si nadie atiende', 'Otra área');
    await choose(dialog, 'Área', 'Posventa');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      after_hours_area_id: 'a2',
      no_answer_area_id: 'a2',
      no_answer_member_id: null,
      delivery: 'call',
      whatsapp: null,
    });
  });

  it('si nadie atiende: una persona con teléfono y fuera del área; cambiar de destino limpia el otro', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([ANA, LUIS, { ...ANA, id: 'm3', name: 'Marta Sosa', phone: '+5493515550000' }]),
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(VENTAS),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    // Por defecto vuelve el agente y no pide nada más.
    expect(within(dialog).getByRole('textbox', { name: 'Si nadie atiende' })).toHaveValue(
      'El agente toma el mensaje',
    );
    expect(within(dialog).queryByRole('textbox', { name: 'Persona' })).not.toBeInTheDocument();
    await choose(dialog, 'Si nadie atiende', 'Una persona');
    // Ana ya está en el área; Luis está inactiva y sin teléfono.
    const list = screen.getByRole('listbox', { name: 'Persona', hidden: true });
    expect(within(list).queryByRole('option', { name: /Ana/, hidden: true })).not.toBeInTheDocument();
    expect(within(list).queryByRole('option', { name: /Luis/, hidden: true })).not.toBeInTheDocument();
    await choose(dialog, 'Persona', /Marta Sosa/);
    // Sin elegir otra cosa, se manda la persona y ninguna área.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      no_answer_member_id: 'm3',
      no_answer_area_id: null,
    });
  });

  it('cambiar de «una persona» a «otra área» no manda la persona', async () => {
    const withPerson = { ...POSVENTA, no_answer_member_id: 'm1' };
    const calls = mockApi({
      'GET /api/v1/handoff-areas': () => jsonResponse([VENTAS, withPerson]),
      'PATCH /api/v1/handoff-areas/a2': () => jsonResponse(withPerson),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Posventa' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Posventa' });
    expect(within(dialog).getByRole('textbox', { name: 'Persona' })).toHaveValue(
      'Ana Pérez · +5493515551234',
    );
    await choose(dialog, 'Si nadie atiende', 'Otra área');
    expect(within(dialog).queryByRole('textbox', { name: 'Persona' })).not.toBeInTheDocument();
    await choose(dialog, 'Área', 'Ventas');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a2')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a2')).toMatchObject({
      no_answer_area_id: 'a1',
      no_answer_member_id: null,
    });
  });

  it('si la persona de «si nadie atiende» se suma al área, se limpia y hay que elegir otra', async () => {
    const withPerson = { ...POSVENTA, no_answer_member_id: 'm1' };
    const calls = mockApi({
      'GET /api/v1/handoff-areas': () => jsonResponse([VENTAS, withPerson]),
      'PATCH /api/v1/handoff-areas/a2': () => jsonResponse(withPerson),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Posventa' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Posventa' });
    expect(within(dialog).getByRole('textbox', { name: 'Persona' })).toHaveValue(
      'Ana Pérez · +5493515551234',
    );
    await choose(dialog, 'Agregar persona al área', /Ana/);
    await waitFor(() => expect(within(dialog).getByRole('textbox', { name: 'Persona' })).toHaveValue(''));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(dialog).findByText(/Elegí la persona/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  it('un área de aviso por WhatsApp pide número y plantilla, y manda las variables en orden', async () => {
    const calls = mockApi({
      ...waRoutes(),
      'GET /api/v1/plan/features': PLAN_WA(true),
      'POST /api/v1/handoff-areas': () => jsonResponse(VENTAS, 201),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Crear área/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva área' });
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Consultas');
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    // Sin timbre ni "Durante la llamada" en un área de aviso.
    expect(within(dialog).queryByLabelText(/Timbre por persona/)).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/Tecla para devolverle/)).not.toBeInTheDocument();
    // Los mensajes propios del aviso.
    expect(within(dialog).getByLabelText('Después de avisar')).toBeInTheDocument();
    expect(within(dialog).queryByLabelText('Antes de transferir')).not.toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear área' }));
    expect(
      await within(dialog).findByText(/Elegí el número de WhatsApp y la plantilla del aviso/),
    ).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/handoff-areas')).toBe(false);

    await choose(dialog, /Número que envía/, /555-0000/);
    await choose(dialog, /Plantilla del aviso/, /equipo_consulta/);
    // Solo las aprobadas.
    const tplList = screen.getByRole('listbox', { name: /Plantilla del aviso/, hidden: true });
    expect(
      within(tplList).queryByRole('option', { name: /en_revision/, hidden: true }),
    ).not.toBeInTheDocument();
    // En el aviso también se ofrece el teléfono de la persona (la opción lleva su detalle).
    await userEvent.click(within(dialog).getByRole('textbox', { name: /Valor de \{\{3\}\}/ }));
    expect(
      await within(screen.getByRole('listbox', { name: /Valor de \{\{3\}\}/, hidden: true })).findByRole(
        'option',
        {
          name: /^cliente/,
          hidden: true,
        },
      ),
    ).toBeInTheDocument();

    // Error de validacion de un modal largo: avisa con una notificacion y lleva el scroll al error.
    const show = vi.spyOn(notifications, 'show');
    const scroll = vi.spyOn(window.HTMLElement.prototype, 'scrollIntoView');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear área' }));
    expect(await within(dialog).findByText(/elegí qué valor va en \{\{1\}\}/)).toBeInTheDocument();
    expect(show).toHaveBeenCalledWith(
      expect.objectContaining({ message: expect.stringMatching(/elegí qué valor va en \{\{1\}\}/) }),
    );
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    show.mockRestore();
    scroll.mockRestore();
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Valor de \{\{1\}\}/ }), 'area');
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Valor de \{\{2\}\}/ }), 'nombre');
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Valor de \{\{3\}\}/ }), 'cliente');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear área' }));

    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/handoff-areas')).toBeDefined());
    expect(sent(calls, 'POST', '/api/v1/handoff-areas')).toMatchObject({
      name: 'Consultas',
      delivery: 'whatsapp',
      whatsapp: {
        account_id: 'wa1',
        template: { name: 'equipo_consulta', language: 'es_AR', params: ['area', 'nombre', 'cliente'] },
        wait_seconds: 120,
      },
    });
    expect(
      (sent(calls, 'POST', '/api/v1/handoff-areas') as { whatsapp: object }).whatsapp,
    ).not.toHaveProperty('call_template');
  });

  it('en la rotación ofrece cliente y lo guarda; guarda rotación, llamada y espera, y al reabrir conserva todo', async () => {
    const saved = {
      ...VENTAS,
      whatsapp: {
        account_id: 'wa1',
        template: { name: 'equipo_rotacion', language: 'es_AR', params: ['cliente'] },
        call_template: { name: 'equipo_llamada', language: 'es_AR', params: ['cliente'] },
        wait_seconds: 90,
      },
    };
    let current: typeof VENTAS = VENTAS;
    const calls = mockApi({
      ...waRoutes(),
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/handoff-areas': () => jsonResponse([current, POSVENTA]),
      'PATCH /api/v1/handoff-areas/a1': () => {
        current = saved;
        return jsonResponse(saved);
      },
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    let dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /555-0000/);
    await userEvent.click(within(dialog).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    await userEvent.click(within(dialog).getByRole('switch', { name: /Al sonar/ }));
    await choose(dialog, /Plantilla de rotación/, /equipo_rotacion/);
    await choose(dialog, /Plantilla al sonar/, /equipo_llamada/);
    const rotationValue = within(dialog).getAllByRole('textbox', { name: /Valor de \{\{1\}\}/ })[1]!;
    await userEvent.click(rotationValue);
    // El teléfono de la persona también se ofrece en la rotación (la opción lleva su detalle).
    const rotationList = within(
      screen.getAllByRole('listbox', { name: /Valor de \{\{1\}\}/, hidden: true })[1]!,
    );
    expect(await rotationList.findByRole('option', { name: /^resumen/, hidden: true })).toBeInTheDocument();
    expect(rotationList.getByRole('option', { name: /^cliente/, hidden: true })).toBeInTheDocument();
    await userEvent.type(rotationValue, 'cliente');
    await userEvent.type(within(dialog).getAllByRole('textbox', { name: /Valor de \{\{1\}\}/ })[0]!, 'cliente');
    const wait = within(dialog).getByLabelText(/Espera por persona/);
    await userEvent.clear(wait);
    await userEvent.type(wait, '90');
    // La rotación trae los mensajes del texto.
    expect(within(dialog).getByLabelText(/Datos del contacto/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      delivery: 'call',
      whatsapp: saved.whatsapp,
    });

    // Reabrir: llega lo guardado.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await waitFor(() => expect(within(dialog).getByLabelText(/Espera por persona/)).toHaveValue('90 s'));
    expect(within(dialog).getByRole('textbox', { name: /Plantilla de rotación/ })).toHaveValue(
      'equipo_rotacion · es_AR',
    );
    expect(within(dialog).getByRole('textbox', { name: /Plantilla al sonar/ })).toHaveValue(
      'equipo_llamada · es_AR',
    );
  });

  it('si la plantilla creció, el campo del {{n}} nuevo acepta el valor y se manda con los guardados', async () => {
    // Guardada con 4 parámetros y la plantilla de Meta ahora tiene 5 {{n}}.
    const guardia = {
      ...VENTAS,
      id: 'a3',
      name: 'Guardia',
      whatsapp: {
        account_id: 'wa1',
        call_template: {
          name: 'derivacion_guardia',
          language: 'es_AR',
          params: ['persona', 'area', 'ficha', 'resumen'],
        },
        wait_seconds: 120,
      },
    };
    const calls = mockApi({
      ...waRoutes(),
      'GET /api/v1/whatsapp/accounts/wa1/templates': () =>
        jsonResponse([
          tpl('derivacion_guardia', 'Llamada de {{1}} en {{2}}. Ficha {{3}}: {{4}}. Cliente {{5}}.'),
        ]),
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/handoff-areas': () => jsonResponse([guardia, POSVENTA]),
      'PATCH /api/v1/handoff-areas/a3': () => jsonResponse(guardia),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Guardia' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Guardia' });
    const field = (n: number) =>
      within(dialog).getByRole('textbox', { name: new RegExp(`Valor de \\{\\{${n}\\}\\}`) });
    // Los cuatro guardados siguen en su campo.
    expect(field(1)).toHaveValue('persona');
    expect(field(2)).toHaveValue('area');
    expect(field(3)).toHaveValue('ficha');
    expect(field(4)).toHaveValue('resumen');
    // El {{5}} del cuerpo acepta el valor, aunque no estuviera en los parámetros guardados.
    expect(field(5)).toHaveValue('');
    await userEvent.type(field(5), 'cliente');
    expect(field(5)).toHaveValue('cliente');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a3')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a3')).toMatchObject({
      whatsapp: {
        call_template: {
          name: 'derivacion_guardia',
          language: 'es_AR',
          params: ['persona', 'area', 'ficha', 'resumen', 'cliente'],
        },
      },
    });
  });

  it('la lista de cada {{n}} trae plataforma, pre-call y herramientas, sin la del post-call', async () => {
    const calls = mockApi({
      ...waRoutes(),
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/agents': () => jsonResponse([AGENT]),
      'GET /api/v1/agents/ag-1': () => jsonResponse({ ...AGENT, definition: AGENT_DEFINITION }),
      'GET /api/v1/clients/c-1/tools': () =>
        jsonResponse([
          clientTool('nota_previa', ['nota']),
          clientTool('buscar_pedido', ['pedido']),
          clientTool('cerrar', ['resultado']),
        ]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /555-0000/);
    await userEvent.click(within(dialog).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    await choose(dialog, /Plantilla de rotación/, /equipo_rotacion/);
    await userEvent.click(within(dialog).getByRole('textbox', { name: /Valor de \{\{1\}\}/ }));
    const list = within(screen.getByRole('listbox', { name: /Valor de \{\{1\}\}/, hidden: true }));
    // Las de la plataforma, con su detalle.
    expect(await list.findByRole('option', { name: /^cliente/, hidden: true })).toHaveTextContent(
      /número oculto/,
    );
    expect(list.getByRole('option', { name: /^nombre/, hidden: true })).toHaveTextContent(/contacto/);
    // El pre-call corre siempre; la herramienta de la conversación, sólo si ya corrió.
    expect(await list.findByRole('option', { name: /^nota/, hidden: true })).toHaveTextContent(/siempre/);
    expect(list.getByRole('option', { name: /^pedido/, hidden: true })).toHaveTextContent(
      /sólo si ya corrió/,
    );
    expect(list.getByRole('option', { name: /^deuda/, hidden: true })).toHaveTextContent(
      /declarada por el agente Agente de Ventas/,
    );
    // La del post-call no llega a una plantilla.
    expect(list.queryByRole('option', { name: /^resultado/, hidden: true })).not.toBeInTheDocument();
    expect(calls.some((c) => c.path === '/api/v1/agents/ag-1')).toBe(true);
  });

  it('un área con las tres plantillas manda el mismo whatsapp; apagar «Al sonar» quita call_template', async () => {
    const full = {
      ...VENTAS,
      whatsapp: {
        account_id: 'wa1',
        template: { name: 'equipo_rotacion', language: 'es_AR', params: ['area'] },
        call_template: { name: 'equipo_llamada', language: 'es_AR', params: ['area'] },
        accept_template: { name: 'equipo_llamada', language: 'es_AR', params: ['cliente'] },
        wait_seconds: 90,
      },
    };
    const calls = mockApi({
      ...waRoutes(),
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/handoff-areas': () => jsonResponse([full, POSVENTA]),
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(full),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    let dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await within(dialog).findByText('Plantilla al sonar');
    // Los tres momentos, por el texto de su label (el modal tiene otros switches).
    const switches = () =>
      Array.from(dialog.querySelectorAll<HTMLInputElement>('input[role="switch"]')).filter((i) =>
        /^(Al sonar|Al aceptar|Rotación por WhatsApp de texto)/.test(
          i.closest('.mantine-Switch-root')?.textContent ?? '',
        ),
      );
    expect(switches().map((i) => i.checked)).toEqual([true, true, true]);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect((sent(calls, 'PATCH', '/api/v1/handoff-areas/a1') as { whatsapp: object }).whatsapp).toEqual(
      full.whatsapp,
    );

    // Se cierra al guardar: se reabre para apagar «Al sonar».
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await within(dialog).findByText('Plantilla al sonar');
    await userEvent.click(switches()[0]!);
    expect(within(dialog).queryByText('Plantilla al sonar')).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'PATCH' && c.path === '/api/v1/handoff-areas/a1')).toHaveLength(
        2,
      ),
    );
    const last = calls.filter((c) => c.method === 'PATCH').at(-1)!;
    expect((last.body as { whatsapp: object }).whatsapp).not.toHaveProperty('call_template');
    expect((last.body as { whatsapp: object }).whatsapp).toHaveProperty('accept_template');
  });

  it('un momento prendido sin plantilla no deja guardar', async () => {
    const calls = mockApi({ ...waRoutes(), 'GET /api/v1/plan/features': PLAN_WA(true) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /555-0000/);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await within(dialog).findByText(/Prendé al menos un momento o quitá el número/),
    ).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('switch', { name: /Al sonar/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(dialog).findByText(/Al sonar: elegí la plantilla o apagalo/)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  it('los mensajes de antes de aceptar dicen qué variables admiten; los demás no', async () => {
    mockApi({
      ...waRoutes(),
      'GET /api/v1/plan/features': PLAN_WA(true),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /555-0000/);
    await userEvent.click(within(dialog).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    await choose(dialog, /Plantilla de rotación/, /equipo_rotacion/);
    const helpOf = (el: HTMLElement) =>
      (el.getAttribute('aria-describedby') ?? '')
        .split(' ')
        .map((id) => document.getElementById(id)?.textContent ?? '')
        .join(' ');
    const help = 'Todavía no lleva los datos de la persona: solo admite {{area}}, {{persona}}, {{horario}}.';
    for (const label of [
      /Al aceptar \(a la persona del equipo\)/,
      /Si toca Aceptar y aún se confirma/,
      /Si ya la tomó otra persona/,
      /Si la solicitud ya se cerró/,
    ]) {
      const field = within(dialog).getByLabelText(label);
      expect(helpOf(field)).toContain(help);
    }
    for (const label of [/Datos del contacto/, /Si falló el registro/, /^Antes de transferir/]) {
      const field = within(dialog).getByLabelText(label);
      expect(helpOf(field)).not.toContain('Todavía no lleva');
    }
  });

  it('la plantilla de rotación sin botón de respuesta rápida lo advierte', async () => {
    mockApi({ ...waRoutes(), 'GET /api/v1/plan/features': PLAN_WA(true) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /555-0000/);
    await userEvent.click(within(dialog).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    await choose(dialog, /Plantilla de rotación/, /equipo_llamada/);
    expect(await within(dialog).findByText(/no tiene un botón de respuesta rápida/)).toBeInTheDocument();
  });

  it('sin WhatsApp en el plan, la sección lo dice y no pide cuentas', async () => {
    const calls = mockApi({ ...waRoutes(), 'GET /api/v1/plan/features': PLAN_WA(false) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    expect(await within(dialog).findByText(/no incluye WhatsApp/)).toBeInTheDocument();
    expect(calls.some((c) => c.path === '/api/v1/whatsapp/accounts')).toBe(false);
  });

  it('sin números conectados, la sección manda a conectar uno', async () => {
    mockApi({
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([{ ...ACCOUNT, status: 'disconnected' }]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    expect(await within(dialog).findByText(/No hay un número de WhatsApp conectado/)).toBeInTheDocument();
  });

  it('con una cuenta QR no pide plantillas, el aviso trae el texto sugerido y el aviso de riesgo', async () => {
    const calls = mockApi({
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT, QR_ACCOUNT]),
      'POST /api/v1/handoff-areas': () => jsonResponse(VENTAS, 201),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Crear área/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva área' });
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Consultas');
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    await choose(dialog, /Número que envía/, /· QR/);
    // En la lista, la cuenta QR va marcada.
    expect(within(dialog).getByRole('textbox', { name: /Número que envía/ })).toHaveValue(
      '+54 9 351 555-1111 · Ventas QR · QR',
    );
    expect(
      await within(dialog).findByRole('textbox', { name: /Texto del aviso/ }),
    ).toHaveValue(DEFAULTS.team_texts.aviso);
    expect(within(dialog).getByText(/canal no oficial de WhatsApp/)).toBeInTheDocument();
    expect(within(dialog).getByText(/puede bloquear el número o cerrar la cuenta/)).toBeInTheDocument();
    expect(calls.some((c) => c.path.includes('/templates'))).toBe(false);

    const text = within(dialog).getByRole('textbox', { name: /Texto del aviso/ });
    await userEvent.clear(text);
    await userEvent.type(text, 'Aviso de area para persona');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear área' }));
    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/handoff-areas')).toBeDefined());
    expect(sent(calls, 'POST', '/api/v1/handoff-areas')).toMatchObject({
      name: 'Consultas',
      delivery: 'whatsapp',
      whatsapp: {
        account_id: 'wa-qr',
        template: { text: 'Aviso de area para persona' },
        wait_seconds: 120,
      },
    });
  });

  it('en un área de llamada con QR cada momento es texto y al cambiar a Cloud se limpian', async () => {
    const calls = mockApi({
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT, QR_ACCOUNT]),
      'GET /api/v1/whatsapp/accounts/wa1/templates': () => jsonResponse(TEMPLATES),
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(VENTAS),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /· QR/);
    expect(await within(dialog).findByText(/canal no oficial de WhatsApp/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    expect(
      within(dialog).getByText(/se manda a una persona por vez y acepta respondiendo el mensaje/),
    ).toBeInTheDocument();
    expect(within(dialog).getByRole('textbox', { name: /Texto de rotación/ })).toHaveValue(
      DEFAULTS.team_texts.rotacion,
    );
    await userEvent.click(within(dialog).getByRole('switch', { name: /Al sonar/ }));
    expect(within(dialog).getByRole('textbox', { name: /Texto al sonar/ })).toHaveValue(
      DEFAULTS.team_texts.llamada,
    );
    await userEvent.click(within(dialog).getByRole('switch', { name: /Al aceptar/ }));
    expect(within(dialog).getByRole('textbox', { name: /Texto al aceptar/ })).toHaveValue(
      DEFAULTS.team_texts.aceptar,
    );
    expect(calls.some((c) => c.path.includes('/templates'))).toBe(false);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      whatsapp: {
        account_id: 'wa-qr',
        template: { text: DEFAULTS.team_texts.rotacion },
        call_template: { text: DEFAULTS.team_texts.llamada },
        accept_template: { text: DEFAULTS.team_texts.aceptar },
        wait_seconds: 120,
      },
    });

    // Al cambiar a una cuenta Cloud, los textos de la QR se limpian y se piden plantillas.
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const again = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(again, /Número que envía/, /· QR/);
    await userEvent.click(within(again).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    expect(within(again).getByRole('textbox', { name: /Texto de rotación/ })).toHaveValue(
      DEFAULTS.team_texts.rotacion,
    );
    await choose(again, /Número que envía/, /555-0000/);
    expect(within(again).queryByText(/canal no oficial de WhatsApp/)).not.toBeInTheDocument();
    expect(within(again).queryByRole('textbox', { name: /Texto de rotación/ })).not.toBeInTheDocument();
    expect(
      await within(again).findByRole('textbox', { name: /Plantilla de rotación/ }),
    ).toBeInTheDocument();
    expect(calls.some((c) => c.path === '/api/v1/whatsapp/accounts/wa1/templates')).toBe(true);
  });

  it('el texto de un momento QR ofrece al tipear {{ las variables de los mensajes del área', async () => {
    mockApi({
      'GET /api/v1/plan/features': PLAN_WA(true),
      'GET /api/v1/whatsapp/accounts': () => jsonResponse([ACCOUNT, QR_ACCOUNT]),
      'GET /api/v1/agents': () => jsonResponse([AGENT]),
      'GET /api/v1/agents/ag-1': () => jsonResponse({ ...AGENT, definition: AGENT_DEFINITION }),
      'GET /api/v1/clients/c-1/tools': () => jsonResponse([clientTool('nota_previa', ['nota'])]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await choose(dialog, /Número que envía/, /· QR/);
    await userEvent.click(within(dialog).getByRole('switch', { name: /Rotación por WhatsApp de texto/ }));
    const text = within(dialog).getByRole('textbox', { name: /Texto de rotación/ });
    await userEvent.clear(text);
    await userEvent.click(text);
    await userEvent.type(text, '{{{{');
    // Las de la plataforma y las del pre-call, como en el valor de una plantilla.
    const optionNames = () =>
      screen.queryAllByRole('option', { hidden: true }).map((o) => o.querySelector('p')?.textContent);
    await waitFor(() => expect(optionNames()).toContain('area'));
    await waitFor(() => expect(optionNames()).toContain('nota'));
    await userEvent.keyboard('{Enter}');
    expect(text).toHaveValue('{{area}}');
  });
});

// ---------- Errores de un campo: mensajes, campos ocultos y horario ----------

/** Ventas con rotación por WhatsApp de texto: se ven los mensajes de antes de aceptar. */
const ROTACION = {
  ...VENTAS,
  messages: { operator_ack: 'Hola {{persona}}', transfer: 'Ya te paso con Ventas.' },
  whatsapp: {
    account_id: 'wa1',
    template: { name: 'equipo_rotacion', language: 'es_AR', params: ['area'] },
    wait_seconds: 90,
  },
};

async function openRotacion(extra: Record<string, () => Response> = {}, defaults: object = DEFAULTS) {
  const calls = mockApi({
    ...waRoutes(),
    'GET /api/v1/plan/features': PLAN_WA(true),
    'GET /api/v1/handoff-areas': () => jsonResponse([ROTACION, POSVENTA]),
    'GET /api/v1/handoff-areas/defaults': () => jsonResponse(defaults),
    ...extra,
  });
  renderWithProviders(<TeamPage />, { me: CLIENT_USER });
  await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
  const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
  const ack = await within(dialog).findByLabelText(/Al aceptar \(a la persona del equipo\)/, {
    selector: 'textarea',
  });
  return { calls, dialog, ack };
}

const ALLOWED = '{{area}}, {{persona}}, {{horario}}';

describe('equipo: errores en el campo', () => {
  it('una variable de más en "Al aceptar" marca el campo con su nombre, avisa y lleva el scroll', async () => {
    const { calls, dialog, ack } = await openRotacion();
    await userEvent.clear(ack);
    await userEvent.type(ack, 'Hola {{{{cliente}}');
    const show = vi.spyOn(notifications, 'show');
    const scroll = vi.spyOn(window.HTMLElement.prototype, 'scrollIntoView');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await within(dialog).findByText(`Todavía no lleva los datos de la persona: solo admite ${ALLOWED}.`),
    ).toBeInTheDocument();
    expect(ack).toHaveAttribute('aria-invalid', 'true');
    expect(show).toHaveBeenCalledWith(
      expect.objectContaining({
        message: `Al aceptar (a la persona del equipo): Todavía no lleva los datos de la persona: solo admite ${ALLOWED}.`,
      }),
    );
    await waitFor(() => expect(scroll).toHaveBeenCalled());
    expect(scroll.mock.instances[0]).toBe(ack);
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
    // Al corregirlo, el error se va.
    await userEvent.clear(ack);
    await userEvent.type(ack, 'Hola {{{{persona}}');
    expect(ack).not.toHaveAttribute('aria-invalid', 'true');
    show.mockRestore();
    scroll.mockRestore();
  });

  it('el error del servidor (errors con messages.<clave>) marca el campo con su nombre, no la clave', async () => {
    // Sin las listas de la API el navegador no valida: lo rechaza el servidor.
    const { dialog, ack } = await openRotacion(
      {
        'PATCH /api/v1/handoff-areas/a1': () =>
          jsonResponse(
            {
              detail: `El mensaje operator_ack todavía no lleva los datos de la persona: solo admite ${ALLOWED}`,
              code: 'invalid',
              errors: [
                {
                  path: 'messages.operator_ack',
                  message: `Todavía no lleva los datos de la persona: solo admite ${ALLOWED}`,
                },
              ],
            },
            422,
          ),
      },
      { ...DEFAULTS, pre_accept_messages: [], pre_accept_variables: [] },
    );
    await userEvent.clear(ack);
    await userEvent.type(ack, 'Hola {{{{cliente}}');
    const show = vi.spyOn(notifications, 'show');
    const scroll = vi.spyOn(window.HTMLElement.prototype, 'scrollIntoView');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await within(dialog).findByText(`Todavía no lleva los datos de la persona: solo admite ${ALLOWED}`),
    ).toBeInTheDocument();
    expect(ack).toHaveAttribute('aria-invalid', 'true');
    const message = show.mock.calls.map((c) => c[0].message).join(' ');
    expect(message).toContain('Al aceptar (a la persona del equipo)');
    expect(message).not.toContain('operator_ack');
    await waitFor(() => expect(scroll.mock.instances[0]).toBe(ack));
    show.mockRestore();
    scroll.mockRestore();
  });

  it('un área de aviso no se bloquea por el timbre, la tecla ni un mensaje oculto inválidos, y conserva lo guardado', async () => {
    const { calls, dialog, ack } = await openRotacion({
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(ROTACION),
    });
    // Lo oculto, mal escrito: la variable de más, el timbre vacío y la tecla *.
    await userEvent.clear(ack);
    await userEvent.type(ack, 'Hola {{{{cliente}}');
    const ring = within(dialog).getByLabelText(/Timbre por persona/);
    await userEvent.clear(ring);
    const digits = within(dialog).getByLabelText(/Tecla para devolverle la llamada a la IA/);
    await userEvent.clear(digits);
    await userEvent.type(digits, '*');
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    expect(within(dialog).queryByLabelText(/Al aceptar/, { selector: 'textarea' })).not.toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    // Se manda lo que ya tenía el área, no lo inválido; los mensajes guardados siguen.
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      delivery: 'whatsapp',
      ring_seconds: 20,
      return_digits: '2',
      messages: { operator_ack: 'Hola {{persona}}', transfer: 'Ya te paso con Ventas.' },
    });
  });

  it('lo oculto que está bien se guarda, y al volver a "Se llama" lo escrito sigue', async () => {
    const { calls, dialog, ack } = await openRotacion({
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(ROTACION),
    });
    await userEvent.clear(ack);
    await userEvent.type(ack, 'Recibido {{{{area}}');
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Se llama' }));
    expect(await within(dialog).findByLabelText(/Al aceptar/, { selector: 'textarea' })).toHaveValue(
      'Recibido {{area}}',
    );
    await userEvent.click(within(dialog).getByRole('radio', { name: 'Solo aviso por WhatsApp' }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      messages: { operator_ack: 'Recibido {{area}}' },
    });
  });

  it('un área que llama sigue validando el timbre y la tecla', async () => {
    const { calls, dialog } = await openRotacion();
    const ring = within(dialog).getByLabelText(/Timbre por persona/);
    await userEvent.clear(ring);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(await within(dialog).findByText('Entre 5 y 60 segundos')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
  });

  it('el error del horario lleva el scroll al campo', async () => {
    const calls = mockApi();
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Quitar franja 1 del lunes' }));
    const scroll = vi.spyOn(window.HTMLElement.prototype, 'scrollIntoView');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    const error = await within(dialog).findByText(/Cargá al menos una franja/);
    await waitFor(() => expect(scroll.mock.instances[0]).toBe(error));
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
    scroll.mockRestore();
  });
});

// ---------- Teléfono IP del equipo (docs/features/TELEFONOS_IP.md) ----------

const IP_USER = 'tel0f1e2d3c4b5a';
const IP_DATA = {
  host: 'sip.atentina.com.ar',
  port: 5062,
  transport: 'tls' as const,
  srtp: true,
  user: IP_USER,
  password: 'ClaveNueva1234567890abcd',
  codec: 'PCMA' as const,
};
/** Una persona que solo tiene teléfono IP: sin celular ni acceso al panel. */
const MARTA: TeamMember = {
  ...ANA,
  id: 'm3',
  name: 'Marta Sosa',
  phone: null,
  ip_phone: { user: IP_USER, status: 'unknown' },
};
/** Otra solo con teléfono IP, para elegirla de respaldo. */
const NICO: TeamMember = {
  ...MARTA,
  id: 'm4',
  name: 'Nico Ferreyra',
  ip_phone: { user: 'tel000000000003', status: 'online' },
};

/** Un número que atiende el equipo, sin personas, para el respaldo «una persona» del editor de Números. */
const NUMBER = {
  id: 'n1',
  e164: '+541155550001',
  label: 'Ventas',
  provider: 'anura',
  client_id: 'c-1',
  client_name: 'Acme',
  assigned_at: '2026-10-01T12:00:00Z',
  created_at: '2026-10-01T12:00:00Z',
  agent_id: null,
  agent_name: null,
  answer_mode: 'team',
  members: [{ id: 'm1', name: 'Ana Pérez', phone: ANA.phone, user_id: null }],
  strategy: 'sequential',
  ring_first: 'phone',
  ring_seconds: 20,
  team_connect_on_answer: false,
  team_hold_music: true,
  team_retry_seconds: 0,
  team_retry_interval_seconds: 30,
  team_retry_message: '',
  team_busy_message: '',
  team_no_answer_message: '',
  record_full_call: false,
  schedule: null,
  team_fallback: 'voicemail',
  team_fallback_member_id: null,
  team_fallback_message: '',
  agent_percent: 0,
  split_experiment: null,
  split_started_at: null,
  split_max_agent_calls: null,
} as PhoneNumber;

describe('equipo: teléfono IP', () => {
  it('la lista muestra En línea, Fuera de línea o Sin datos', async () => {
    mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([
          { ...ANA, ip_phone: { user: 'tel000000000001', status: 'online' } },
          { ...LUIS, ip_phone: { user: 'tel000000000002', status: 'offline' } },
          MARTA,
        ]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    const ana = await screen.findByRole('row', { name: /^Ana Pérez/ });
    expect(within(ana).getByText('En línea')).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /^Luis Gómez/ })).getByText('Fuera de línea'),
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('row', { name: /^Marta Sosa/ })).getByText('Sin datos'),
    ).toBeInTheDocument();
  });

  it('crea una persona solo con teléfono IP y muestra los datos una sola vez', async () => {
    const calls = mockApi({
      'POST /api/v1/team': () => jsonResponse({ ...MARTA, phone: null }, 201),
      'POST /api/v1/team/m3/ip-phone': () => jsonResponse(IP_DATA),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Agregar persona/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva persona del equipo' });
    await userEvent.type(within(dialog).getByLabelText('Nombre'), 'Marta Sosa');
    // Sin celular ni panel: el teléfono IP alcanza.
    await userEvent.click(within(dialog).getByRole('switch', { name: /Teléfono IP/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar persona' }));
    await waitFor(() => expect(sent(calls, 'POST', '/api/v1/team')).toBeDefined());
    expect(sent(calls, 'POST', '/api/v1/team')).toEqual({
      name: 'Marta Sosa',
      phone: null,
      active: true,
      whatsapp_notify: false,
      ip_phone: true,
    });

    const data = await screen.findByRole('dialog', { name: 'Teléfono IP de Marta Sosa' });
    expect(within(data).getByText('sip.atentina.com.ar')).toBeInTheDocument();
    expect(within(data).getByText('5062')).toBeInTheDocument();
    expect(within(data).getByText('TLS')).toBeInTheDocument();
    expect(within(data).getByText('Activado')).toBeInTheDocument();
    expect(within(data).getByText(IP_USER)).toBeInTheDocument();
    expect(within(data).getByText(IP_DATA.password)).toBeInTheDocument();
    expect(within(data).getByText(/se muestra una sola vez/)).toBeInTheDocument();

    await userEvent.click(within(data).getByRole('button', { name: 'Listo' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(screen.queryByText(IP_DATA.password)).not.toBeInTheDocument();
  });

  it('al reabrir el teléfono IP no vuelve a mostrar la clave', async () => {
    mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([{ ...ANA, ip_phone: { user: IP_USER, status: 'online' } }]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Teléfono IP de Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    expect(within(dialog).getByText(IP_USER)).toBeInTheDocument();
    expect(within(dialog).getByText('En línea')).toBeInTheDocument();
    expect(within(dialog).getByText(/no se puede volver a ver/)).toBeInTheDocument();
    expect(within(dialog).queryByText(IP_DATA.password)).not.toBeInTheDocument();
    expect(within(dialog).queryByText('Clave')).not.toBeInTheDocument();
  });

  it('genera los datos de una persona que todavía no tiene teléfono IP', async () => {
    const calls = mockApi({ 'POST /api/v1/team/m1/ip-phone': () => jsonResponse(IP_DATA) });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Teléfono IP de Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    expect(within(dialog).getByText(/no ocupa una línea/)).toBeInTheDocument();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generar datos' }));
    expect(await screen.findByText(IP_DATA.password)).toBeInTheDocument();
    expect(
      calls.some((c) => c.method === 'POST' && c.path === '/api/v1/team/m1/ip-phone'),
    ).toBe(true);
  });

  it('regenerar avisa que el equipo queda fuera de línea y pide confirmación', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([{ ...ANA, ip_phone: { user: IP_USER, status: 'online' } }]),
      'POST /api/v1/team/m1/ip-phone': () =>
        jsonResponse({ ...IP_DATA, password: 'OtraClave0987654321wxyz' }),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Teléfono IP de Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Generar clave nueva' }));
    const confirm = await screen.findByRole('dialog', { name: /Generar una clave nueva/ });
    expect(within(confirm).getByText(/queda fuera de línea/)).toBeInTheDocument();
    // Cancelar no genera nada: la clave se muestra solo si se confirma.
    await userEvent.click(within(confirm).getByRole('button', { name: 'Cancelar' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: /Generar una clave nueva/ })).not.toBeInTheDocument());
    expect(calls.some((c) => c.method === 'POST')).toBe(false);

    await userEvent.click(within(dialog).getByRole('button', { name: 'Generar clave nueva' }));
    const again = await screen.findByRole('dialog', { name: /Generar una clave nueva/ });
    await userEvent.click(within(again).getByRole('button', { name: 'Generar' }));
    expect(await screen.findByText('OtraClave0987654321wxyz')).toBeInTheDocument();
    expect(screen.queryByText(IP_DATA.password)).not.toBeInTheDocument();
  });

  it('quita el teléfono IP con confirmación', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([{ ...ANA, phone: null, ip_phone: { user: IP_USER, status: 'unknown' } }]),
      'DELETE /api/v1/team/m1/ip-phone': () => new Response(null, { status: 204 }),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Teléfono IP de Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Quitar' }));
    const confirm = await screen.findByRole('dialog', { name: /Quitar el teléfono IP de Ana Pérez/ });
    await userEvent.click(within(confirm).getByRole('button', { name: 'Quitar' }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'DELETE' && c.path === '/api/v1/team/m1/ip-phone'),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('si quitar deja a la persona sin destino, avisa con el error de la API', async () => {
    mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([{ ...ANA, phone: null, ip_phone: { user: IP_USER, status: 'unknown' } }]),
      'DELETE /api/v1/team/m1/ip-phone': () =>
        jsonResponse(
          { detail: 'La persona quedaría sin teléfono ni acceso al panel', code: 'no_destination' },
          422,
        ),
    });
    const show = vi.spyOn(notifications, 'show');
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Teléfono IP de Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Quitar' }));
    const confirm = await screen.findByRole('dialog', { name: /Quitar el teléfono IP de Ana Pérez/ });
    await userEvent.click(within(confirm).getByRole('button', { name: 'Quitar' }));
    await waitFor(() =>
      expect(
        show.mock.calls.some(
          (c) => String(c[0].message).includes('sin teléfono ni acceso al panel'),
        ),
      ).toBe(true),
    );
    show.mockRestore();
  });
});

describe('equipo: teléfono IP desde Editar', () => {
  it('muestra el usuario y el estado, y abre el teléfono IP encima del Editar', async () => {
    mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([{ ...ANA, ip_phone: { user: IP_USER, status: 'offline' } }, LUIS]),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    expect(within(dialog).getByText(IP_USER)).toBeInTheDocument();
    expect(within(dialog).getByText('Fuera de línea')).toBeInTheDocument();
    expect(within(dialog).getByText(/generá una clave nueva/)).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole('button', { name: 'Gestionar' }));
    const ip = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    expect(within(ip).getByRole('button', { name: 'Generar clave nueva' })).toBeInTheDocument();
    // El Editar sigue abierto debajo, con lo cargado.
    expect(within(dialog).getByLabelText('Nombre')).toHaveValue('Ana Pérez');
  });

  it('sin teléfono IP ofrece agregarlo y «Generar datos» crea la cuenta', async () => {
    const calls = mockApi({
      'POST /api/v1/team/m1/ip-phone': () => jsonResponse(IP_DATA),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar a Ana Pérez' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar teléfono IP' }));
    const ip = await screen.findByRole('dialog', { name: 'Teléfono IP de Ana Pérez' });
    await userEvent.click(within(ip).getByRole('button', { name: 'Generar datos' }));
    expect(await screen.findByText(IP_DATA.password)).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/team/m1/ip-phone')).toBe(true);
  });

  it('con rol Usuario no muestra la sección ni sus botones', async () => {
    mockApi({
      'GET /api/v1/team': () =>
        jsonResponse([{ ...ANA, ip_phone: { user: IP_USER, status: 'online' } }]),
    });
    renderWithProviders(
      <MemberModal
        member={{ ...ANA, ip_phone: { user: IP_USER, status: 'online' } }}
        onClose={() => undefined}
      />,
      { me: { ...CLIENT_USER, client_role: 'user' } },
    );
    const dialog = await screen.findByRole('dialog', { name: 'Editar a Ana Pérez' });
    expect(within(dialog).queryByText('Teléfono IP')).not.toBeInTheDocument();
    expect(within(dialog).queryByText(IP_USER)).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: 'Gestionar' })).not.toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Agregar teléfono IP' }),
    ).not.toBeInTheDocument();
  });

  it('el alta sigue con el switch de teléfono IP y sin la sección de edición', async () => {
    mockApi();
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: /Agregar persona/ }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva persona del equipo' });
    expect(within(dialog).getByRole('switch', { name: /Teléfono IP/ })).toBeInTheDocument();
    expect(
      within(dialog).queryByRole('button', { name: 'Agregar teléfono IP' }),
    ).not.toBeInTheDocument();
  });
});

describe('equipo: teléfono IP en áreas y números', () => {
  it('«Si nadie atiende» y la lista del área aceptan una persona con solo teléfono IP', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([ANA, LUIS, MARTA, NICO]),
      'PATCH /api/v1/handoff-areas/a1': () => jsonResponse(VENTAS),
    });
    renderWithProviders(<TeamPage />, { me: CLIENT_USER });
    await userEvent.click(await screen.findByRole('button', { name: 'Editar el área Ventas' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar área Ventas' });
    // En la lista del área dice «Teléfono IP» en vez de «Sin teléfono».
    await choose(dialog, 'Agregar persona al área', /Marta Sosa/);
    expect(within(dialog).getByText('Teléfono IP')).toBeInTheDocument();
    expect(within(dialog).queryByText('Sin teléfono')).not.toBeInTheDocument();
    // Y se puede elegir de respaldo a otra sin celular, fuera del área.
    await choose(dialog, 'Si nadie atiende', 'Una persona');
    const list = screen.getByRole('listbox', { name: 'Persona', hidden: true });
    expect(
      within(list).getByRole('option', { name: /Nico Ferreyra · Teléfono IP/, hidden: true }),
    ).toBeInTheDocument();
    await choose(dialog, 'Persona', /Nico Ferreyra/);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/handoff-areas/a1')).toMatchObject({
      no_answer_member_id: 'm4',
      member_ids: ['m1', 'm3'],
    });
  });

  it('en Números, la persona de respaldo puede tener solo teléfono IP', async () => {
    const calls = mockApi({
      'GET /api/v1/team': () => jsonResponse([ANA, LUIS, MARTA, NICO]),
      'PATCH /api/v1/phone-numbers/n1': () => jsonResponse(NUMBER),
    });
    renderWithProviders(<EditNumberModal number={NUMBER} onClose={() => {}} />, { me: CLIENT_USER });
    const dialog = await screen.findByRole('dialog', { name: 'Editar +541155550001' });
    await choose(dialog, 'Si nadie atiende', 'Llama a una persona');
    const list = screen.getByRole('listbox', { name: 'Persona', hidden: true });
    expect(
      within(list).getByRole('option', { name: /Marta Sosa · Teléfono IP/, hidden: true }),
    ).toBeInTheDocument();
    await choose(dialog, 'Persona', /Marta Sosa/);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(sent(calls, 'PATCH', '/api/v1/phone-numbers/n1')).toBeDefined());
    expect(sent(calls, 'PATCH', '/api/v1/phone-numbers/n1')).toMatchObject({
      team_fallback: 'member',
      team_fallback_member_id: 'm3',
    });
  });
});
