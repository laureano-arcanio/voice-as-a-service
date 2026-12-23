import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ADMIN, jsonResponse, renderWithProviders } from '@/test/render';
import { TiersPage } from './TiersPage';

const TIER = {
  id: 't1',
  name: 'Free',
  description: '',
  max_concurrent_calls: 2,
  max_calls_per_hour: 20,
  max_calls_per_day: 20,
  max_calls_per_month: null,
  unified_minutes: true,
  call_minutes: null,
  inbound_minutes: null,
  outbound_minutes: null,
  max_phone_numbers: 1,
  api_llm_input_tokens: 0,
  api_llm_output_tokens: 0,
  api_tts_minutes: 0,
  api_stt_minutes: 0,
  api_rate_limit: 60,
  campaign_channels: ['whatsapp', 'voice'],
  max_campaigns_per_month: 5,
  max_campaign_contacts: 500,
  max_campaign_concurrency: null,
  max_contacts: 1000,
  max_wa_qr_accounts: 0,
  max_knowledge_entries: 0,
  media_storage_mb: 200,
  campaign_followup: true,
  created_at: '2026-10-01T00:00:00Z',
  clients_count: 0,
};

function mockApi() {
  const created: Record<string, unknown>[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(String(input));
      if (req.method === 'POST') {
        const body = await req.json();
        created.push(body);
        return jsonResponse({ ...TIER, ...body, id: 't2' }, 201);
      }
      return jsonResponse([TIER]);
    }),
  );
  return created;
}

describe('TiersPage', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('lista solo lo básico de cada tier', async () => {
    mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    expect(await screen.findByText('Free')).toBeInTheDocument();
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual([
      'Nombre',
      'Precio/mes',
      'Simultáneas',
      'Minutos',
      'Números',
      'Clientes',
      '',
    ]);
    expect(screen.getByText('Ilimitado')).toBeInTheDocument();
    expect(screen.queryByText('20 / 20 / Ilimitado')).not.toBeInTheDocument();
  });

  it('crea un tier con los límites de llamadas y los de la API por defecto', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    await userEvent.type(screen.getByLabelText('Por hora'), '50');
    await userEvent.type(screen.getByLabelText('Personas del equipo'), '3');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({
      name: 'Pro',
      max_calls_per_hour: 50,
      max_calls_per_day: null,
      max_calls_per_month: null,
      max_concurrent_calls: null,
      api_llm_input_tokens: 0,
      api_rate_limit: 60,
      max_team_members: 3,
      max_call_links: null,
    });
  });

  it('minutos: bolsa unificada por defecto y dos bolsas al elegirlo', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    // Por defecto, una sola bolsa: se carga "Minutos del plan" y no hay entrantes/salientes.
    await userEvent.type(screen.getByLabelText('Minutos del plan'), '300');
    expect(screen.queryByLabelText('Minutos entrantes')).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole('radio', { name: 'Dos bolsas' }));
    expect(screen.queryByLabelText('Minutos del plan')).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText('Minutos entrantes'), '100');
    await userEvent.type(screen.getByLabelText('Minutos salientes'), '50');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({
      unified_minutes: false,
      call_minutes: 300,
      inbound_minutes: 100,
      outbound_minutes: 50,
    });
  });

  it('llamadas directas: apagadas en un tier nuevo y se mandan al prenderlas', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    const direct = screen.getByRole('switch', { name: /Llamadas directas \(teléfono del equipo\)/ });
    expect(direct).not.toBeChecked();
    await userEvent.click(direct);
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ direct_calls: true });
  });

  it('un tier nuevo no incluye campañas; se habilitan por canal con sus topes', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    expect(screen.getByRole('checkbox', { name: 'WhatsApp' })).not.toBeChecked();
    await userEvent.click(screen.getByRole('checkbox', { name: 'Llamadas' }));
    await userEvent.type(screen.getByLabelText('Campañas por mes'), '10');
    await userEvent.type(screen.getByLabelText('Llamadas simultáneas por campaña'), '4');
    await userEvent.click(screen.getByRole('switch', { name: /Seguimiento por WhatsApp/ }));
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({
      campaign_channels: ['voice'],
      max_campaigns_per_month: 10,
      max_campaign_contacts: null,
      max_campaign_concurrency: 4,
      max_contacts: null,
      campaign_followup: true,
    });
  });

  it('números por QR: 0 en un tier nuevo y se guarda el campo', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    expect(screen.getByLabelText('Números por QR')).toHaveValue('0');
    await userEvent.clear(screen.getByLabelText('Números por QR'));
    await userEvent.type(screen.getByLabelText('Números por QR'), '2');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ max_wa_qr_accounts: 2 });
  });

  it('entradas de conocimiento: 0 en un tier nuevo, se guarda y vacío es sin tope', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    const input = screen.getByLabelText('Entradas de conocimiento');
    expect(input).toHaveValue('0');
    await userEvent.clear(input);
    await userEvent.type(input, '25');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ max_knowledge_entries: 25 });

    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Sin tope');
    await userEvent.clear(screen.getByLabelText('Entradas de conocimiento'));
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(2));
    expect(created[1]).toMatchObject({ max_knowledge_entries: null });
  });

  it('chat web: apagado en un tier nuevo y se guardan sus límites', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    await userEvent.type(screen.getByLabelText('Widgets'), '2');
    await userEvent.type(screen.getByLabelText('Conversaciones por mes'), '300');
    await userEvent.type(screen.getByLabelText('Chats a la vez'), '3');
    await userEvent.type(screen.getByLabelText('Turnos por mes'), '3000');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({
      max_web_widgets: 2,
      web_chat_conversations_month: 300,
      web_chat_max_concurrent: 3,
      web_chat_turns_month: 3000,
    });
  });

  it('espacio para imágenes y videos: 200 MB en un tier nuevo, 0 o vacío se guardan', async () => {
    const created = mockApi();
    renderWithProviders(<TiersPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Pro');
    const input = screen.getByLabelText('Espacio para imágenes y videos (MB)');
    expect(input).toHaveValue('200');
    await userEvent.clear(input);
    await userEvent.type(input, '0');
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ media_storage_mb: 0 });

    await userEvent.click(await screen.findByRole('button', { name: /Nuevo tier/ }));
    await userEvent.type(screen.getByLabelText(/Nombre/), 'Sin tope');
    await userEvent.clear(screen.getByLabelText('Espacio para imágenes y videos (MB)'));
    await userEvent.click(screen.getByRole('button', { name: 'Guardar' }));
    await waitFor(() => expect(created).toHaveLength(2));
    expect(created[1]).toMatchObject({ media_storage_mb: null });
  });
});
