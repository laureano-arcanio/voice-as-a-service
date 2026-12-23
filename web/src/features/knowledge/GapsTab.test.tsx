import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import type { KnowledgeBase, KnowledgeEntry, KnowledgeGap, KnowledgeMedia } from './api';
import { KnowledgePage } from './KnowledgePage';

const BASE_PRECIOS: KnowledgeBase = {
  id: 'kb-precios',
  slug: 'precios',
  name: 'Precios',
  description: 'Lista de precios',
  revision: 2,
  used_by: [],
  has_media: false,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

const BASE_HORARIOS: KnowledgeBase = {
  id: 'kb-horarios',
  slug: 'horarios',
  name: 'Horarios',
  description: 'Días y horas de atención',
  revision: 1,
  used_by: [],
  has_media: false,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T10:00:00Z',
};

const ENTRY_UBICACION: KnowledgeEntry = {
  id: 'e-2',
  base: 'horarios',
  title: '¿Dónde queda?',
  content: 'Av. Siempre Viva 123',
  enabled: true,
  source: 'manual',
  media_text: '',
  embedded: true,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T10:00:00Z',
};

const GAP_ESTACIONAMIENTO: KnowledgeGap = {
  id: 'g-1',
  question: '¿Tienen estacionamiento?',
  occurrences: 3,
  last_seen_at: '2026-12-21T15:00:00Z',
  status: 'pending',
  team_answer: 'Sí, en el subsuelo.',
  agent_id: 'ag-1',
  base: 'horarios',
  entry_id: null,
  similar_entry: { id: 'e-2', base: 'horarios', title: '¿Dónde queda?' },
  conversations: [
    {
      conversation_id: 'cv-1',
      excerpt: '¿Tienen estacionamiento?',
      created_at: '2026-12-21T14:00:00Z',
    },
    {
      conversation_id: 'cv-2',
      excerpt: '¿Dónde dejo el auto?',
      created_at: '2026-12-20T14:00:00Z',
    },
  ],
  created_at: '2026-12-20T10:00:00Z',
};

const GAP_ENVIOS: KnowledgeGap = {
  id: 'g-2',
  question: '¿Hacen envíos?',
  occurrences: 1,
  last_seen_at: '2026-12-20T15:00:00Z',
  status: 'pending',
  team_answer: null,
  agent_id: 'ag-1',
  base: 'precios',
  entry_id: null,
  similar_entry: null,
  conversations: [
    {
      conversation_id: 'cv-3',
      excerpt: '¿Hacen envíos?',
      created_at: '2026-12-20T13:00:00Z',
    },
  ],
  created_at: '2026-12-20T10:00:00Z',
};

const plan = {
  client_id: 'c-1',
  tier_name: 'Sucursal',
  free: false,
  features: { knowledge: { enabled: true, reason: null } },
};

type Call = { method: string; path: string; body: unknown };

function mockApi(
  handler: (req: { method: string; path: string; url: URL; body: unknown }) => Response | undefined,
) {
  const calls: Call[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      let body: unknown = null;
      if (req.method !== 'GET' && req.method !== 'DELETE') {
        if ((req.headers.get('content-type') ?? '').startsWith('multipart/form-data')) {
          const form = await req.clone().formData();
          body = { file: form.get('file'), description: form.get('description') };
        } else {
          const text = await req.clone().text();
          if (text) {
            try {
              body = JSON.parse(text);
            } catch {
              body = text;
            }
          }
        }
      }
      calls.push({ method: req.method, path: url.pathname, body });
      return (
        handler({ method: req.method, path: url.pathname, url, body }) ??
        jsonResponse({ detail: 'no mock' }, 404)
      );
    }),
  );
  return calls;
}

function gapsRoute(getGaps: () => KnowledgeGap[]) {
  return () => {
    const items = getGaps();
    return jsonResponse({ items, total: items.length, pending: items.length });
  };
}

afterEach(() => vi.unstubAllGlobals());

/** jsdom 30 no arma bien el multipart con su FormData: usa el FormData de Node para la subida. */
async function useNodeMultipart() {
  const response = new Response('a=b', {
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
  });
  vi.stubGlobal('FormData', (await response.formData()).constructor);
}

/** Archivo de prueba: FormData lo convierte a su nombre (toString). */
const testFile = (name: string, type: string): File =>
  ({ name, type, size: 3, toString: () => name }) as unknown as File;

describe('Conocimiento: pendientes', () => {
  it('lista los pendientes con ocurrencias, borrador, entrada parecida y enlaces a conversaciones', async () => {
    const gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'GET' && path.includes('/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
      void gaps;
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });

    expect(await screen.findByText('¿Tienen estacionamiento?')).toBeInTheDocument();
    expect(screen.getByText('¿Hacen envíos?')).toBeInTheDocument();
    expect(screen.getByText('3 veces')).toBeInTheDocument();
    expect(screen.getByText('1 vez')).toBeInTheDocument();
    expect(screen.getByText('Borrador del equipo')).toBeInTheDocument();
    expect(screen.getByText('Sí, en el subsuelo.')).toBeInTheDocument();
    expect(screen.getByText('Base sugerida: horarios')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /¿Dónde queda\?/ })).toHaveAttribute(
      'href',
      '/knowledge?base=horarios',
    );
    expect(screen.getByRole('link', { name: /¿Tienen estacionamiento\? ·/ })).toHaveAttribute(
      'href',
      '/calls/cv-1',
    );
    expect(screen.getByRole('link', { name: /¿Dónde dejo el auto\? ·/ })).toHaveAttribute(
      'href',
      '/calls/cv-2',
    );
    expect(screen.getAllByRole('button', { name: 'Responder y agregar' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Fusionar con entrada' })).toHaveLength(2);
    expect(screen.getAllByRole('button', { name: 'Descartar' })).toHaveLength(2);
  });

  it('responde y agrega con base y respuesta editables', async () => {
    let gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-gaps/g-1/answer') {
        gaps = gaps.filter((g) => g.id !== 'g-1');
        return jsonResponse({ gap_id: 'g-1', entry_id: 'e-9', status: 'answered' });
      }
      if (method === 'GET' && path.includes('/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');

    await userEvent.click(screen.getAllByRole('button', { name: 'Responder y agregar' })[0]!);
    const dialog = await screen.findByRole('dialog', { name: 'Responder y agregar' });
    const answer = within(dialog).getByRole('textbox', { name: 'Respuesta' });
    expect(answer).toHaveValue('Sí, en el subsuelo.');
    await userEvent.clear(answer);
    await userEvent.type(answer, 'Sí, en el subsuelo, sin cargo.');

    // Cambia la base sugerida (horarios) por precios.
    await userEvent.click(within(dialog).getByRole('textbox', { name: 'Base' }));
    const options = await screen.findAllByRole('option', {
      name: 'Precios (precios)',
      hidden: true,
    });
    await userEvent.click(options.at(-1)!);
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Responder y agregar' }),
    );
    await waitFor(() =>
      expect(
        calls.find(
          (c) => c.method === 'POST' && c.path === '/api/v1/clients/c-1/knowledge-gaps/g-1/answer',
        )?.body,
      ).toEqual({
        base: 'precios',
        title: '¿Tienen estacionamiento?',
        content: 'Sí, en el subsuelo, sin cargo.',
      }),
    );
    await waitFor(() =>
      expect(screen.queryByText('¿Tienen estacionamiento?')).not.toBeInTheDocument(),
    );
    expect(screen.getByText('¿Hacen envíos?')).toBeInTheDocument();
  });

  it('responde y agrega con una foto: crea la entrada y después sube el archivo', async () => {
    await useNodeMultipart();
    let gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-gaps/g-1/answer') {
        gaps = gaps.filter((g) => g.id !== 'g-1');
        return jsonResponse({ gap_id: 'g-1', entry_id: 'e-new', status: 'answered' });
      }
      if (method === 'POST' && path.endsWith('/entries/e-new/media')) {
        const media: KnowledgeMedia = {
          id: 'm-1',
          entry_id: 'e-new',
          tipo: 'imagen',
          mime: 'image/jpeg',
          description: 'El estacionamiento',
          position: 0,
          width: 800,
          height: 600,
          duration_ms: null,
          bytes: 10,
          created_at: '2026-12-21T10:00:00Z',
        };
        return jsonResponse(media, 201);
      }
      if (method === 'GET' && path.includes('/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');
    await userEvent.click(screen.getAllByRole('button', { name: 'Responder y agregar' })[0]!);
    const dialog = await screen.findByRole('dialog', { name: 'Responder y agregar' });
    const foto = testFile('foto.jpg', 'image/jpeg');
    fireEvent.drop(within(dialog).getByRole('region', { name: 'Agregar fotos y videos' }), {
      dataTransfer: { files: [foto] },
    });

    // Sin descripción no crea la entrada ni sube nada.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Responder y agregar' }));
    expect(
      await within(dialog).findByText('Completá la descripción de cada archivo.'),
    ).toBeInTheDocument();
    expect(
      calls.some((c) => c.method === 'POST' && c.path.endsWith('/g-1/answer')),
    ).toBe(false);

    await userEvent.type(
      within(dialog).getByRole('textbox', { name: 'Descripción de foto.jpg' }),
      'El estacionamiento',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Responder y agregar' }));
    await waitFor(() =>
      expect(
        calls.find((c) => c.method === 'POST' && c.path.endsWith('/g-1/answer'))?.body,
      ).toEqual({
        base: 'horarios',
        title: '¿Tienen estacionamiento?',
        content: 'Sí, en el subsuelo.',
      }),
    );
    await waitFor(() => {
      const post = calls.find(
        (c) =>
          c.method === 'POST' &&
          c.path === '/api/v1/clients/c-1/knowledge-bases/horarios/entries/e-new/media',
      );
      expect(post).toBeTruthy();
      expect(post!.body).toMatchObject({ description: 'El estacionamiento' });
      expect((post!.body as { file: string }).file).toBe('foto.jpg');
    });
    await waitFor(() =>
      expect(screen.queryByText('¿Tienen estacionamiento?')).not.toBeInTheDocument(),
    );
  });

  it('si la subida falla después de crear la entrada, avisa y permite reintentar', async () => {
    await useNodeMultipart();
    let gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    let mediaPosts = 0;
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-gaps/g-1/answer') {
        gaps = gaps.filter((g) => g.id !== 'g-1');
        return jsonResponse({ gap_id: 'g-1', entry_id: 'e-new', status: 'answered' });
      }
      if (method === 'POST' && path.endsWith('/entries/e-new/media')) {
        mediaPosts += 1;
        if (mediaPosts === 1)
          return jsonResponse({ detail: 'El archivo supera los 16 MB.', code: 'media_too_large' }, 422);
        return jsonResponse(
          {
            id: 'm-1',
            entry_id: 'e-new',
            tipo: 'video',
            mime: 'video/mp4',
            description: 'Recorrido',
            position: 0,
            width: 720,
            height: 1280,
            duration_ms: 5000,
            bytes: 10,
            created_at: '2026-12-21T10:00:00Z',
          },
          201,
        );
      }
      if (method === 'GET' && path.includes('/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');
    await userEvent.click(screen.getAllByRole('button', { name: 'Responder y agregar' })[0]!);
    const dialog = await screen.findByRole('dialog', { name: 'Responder y agregar' });
    const video = testFile('video.mp4', 'video/mp4');
    fireEvent.drop(within(dialog).getByRole('region', { name: 'Agregar fotos y videos' }), {
      dataTransfer: { files: [video] },
    });
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: 'Descripción de video.mp4' }),
      'Recorrido',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Responder y agregar' }));

    expect(
      await within(dialog).findByText(
        /La entrada se creó, pero no se pudo subir video\.mp4: El archivo supera los 16 MB\./,
      ),
    ).toBeInTheDocument();
    expect(
      calls.filter((c) => c.method === 'POST' && c.path.endsWith('/g-1/answer')),
    ).toHaveLength(1);
    expect(mediaPosts).toBe(1);

    // Reintenta la subida del archivo que quedó pendiente y cierra.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Subir medios' }));
    await waitFor(() => expect(mediaPosts).toBe(2));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    expect(
      calls.filter((c) => c.method === 'POST' && c.path.endsWith('/g-1/answer')),
    ).toHaveLength(1);
    expect(
      calls.filter((c) => c.method === 'POST' && c.path.endsWith('/entries/e-new/media')),
    ).toHaveLength(2);
  });

  it('fusiona con una entrada del cliente sin cambiar el contenido si va vacío', async () => {
    let gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/horarios/entries')) {
        return jsonResponse({ items: [ENTRY_UBICACION], total: 1 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-gaps/g-1/merge') {
        gaps = gaps.filter((g) => g.id !== 'g-1');
        return jsonResponse({ gap_id: 'g-1', entry_id: 'e-2', status: 'answered' });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');

    await userEvent.click(screen.getAllByRole('button', { name: 'Fusionar con entrada' })[0]!);
    const dialog = await screen.findByRole('dialog', { name: 'Fusionar con entrada' });
    // La entrada parecida viene preseleccionada; se puede cambiar por cualquier entrada del cliente.
    const select = within(dialog).getByRole('textbox', { name: 'Entrada' });
    await waitFor(() => expect(select).toBeEnabled());
    expect(select).toHaveValue('horarios · ¿Dónde queda?');
    expect(within(dialog).getByText(/Av\. Siempre Viva 123/)).toBeInTheDocument();

    await userEvent.click(within(dialog).getByRole('button', { name: 'Fusionar' }));
    await waitFor(() =>
      expect(
        calls.find(
          (c) => c.method === 'POST' && c.path === '/api/v1/clients/c-1/knowledge-gaps/g-1/merge',
        )?.body,
      ).toEqual({ entry_id: 'e-2' }),
    );
    await waitFor(() =>
      expect(screen.queryByText('¿Tienen estacionamiento?')).not.toBeInTheDocument(),
    );
  });

  it('fusiona con una entrada elegida y reemplaza el contenido si se escribe', async () => {
    let gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/horarios/entries')) {
        return jsonResponse({ items: [ENTRY_UBICACION], total: 1 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-gaps/g-1/merge') {
        gaps = gaps.filter((g) => g.id !== 'g-1');
        return jsonResponse({ gap_id: 'g-1', entry_id: 'e-2', status: 'answered' });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');
    await userEvent.click(screen.getAllByRole('button', { name: 'Fusionar con entrada' })[0]!);
    const dialog = await screen.findByRole('dialog', { name: 'Fusionar con entrada' });
    const select = within(dialog).getByRole('textbox', { name: 'Entrada' });
    await waitFor(() => expect(select).toBeEnabled());
    await userEvent.click(within(dialog).getByRole('textbox', { name: 'Respuesta (opcional)' }));
    await userEvent.paste('Av. Siempre Viva 123, con estacionamiento.');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Fusionar' }));
    await waitFor(() =>
      expect(
        calls.find(
          (c) => c.method === 'POST' && c.path === '/api/v1/clients/c-1/knowledge-gaps/g-1/merge',
        )?.body,
      ).toEqual({
        entry_id: 'e-2',
        content: 'Av. Siempre Viva 123, con estacionamiento.',
      }),
    );
  });

  it('descarta con confirmación y desaparece de pendientes', async () => {
    let gaps = [GAP_ESTACIONAMIENTO, GAP_ENVIOS];
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => gaps)();
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-gaps/g-1/dismiss') {
        gaps = gaps.filter((g) => g.id !== 'g-1');
        return jsonResponse({ gap_id: 'g-1', entry_id: null, status: 'dismissed' });
      }
      if (method === 'GET' && path.includes('/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');
    await userEvent.click(screen.getAllByRole('button', { name: 'Descartar' })[0]!);
    const confirm = await screen.findByRole('dialog');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Descartar' }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.method === 'POST' && c.path === '/api/v1/clients/c-1/knowledge-gaps/g-1/dismiss',
        ),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(screen.queryByText('¿Tienen estacionamiento?')).not.toBeInTheDocument(),
    );
  });

  it('en un hueco que volvió, «Fusionar con entrada» preselecciona la entrada que lo respondía', async () => {
    const entryHorario: KnowledgeEntry = {
      ...ENTRY_UBICACION,
      id: 'e-3',
      title: 'Horario de atención',
      content: 'De lunes a viernes de 9 a 18.',
    };
    const gap: KnowledgeGap = {
      ...GAP_ESTACIONAMIENTO,
      id: 'g-vuelto',
      entry_id: 'e-3',
      answered_at: '2026-12-21T16:00:00Z',
      answered_entry: {
        id: 'e-3',
        title: 'Horario de atención',
        base: 'horarios',
        enabled: true,
        in_agent: true,
      },
    };
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => [gap])();
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/horarios/entries')) {
        return jsonResponse({ items: [ENTRY_UBICACION, entryHorario], total: 2 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');
    await userEvent.click(screen.getByRole('button', { name: 'Fusionar con entrada' }));
    const dialog = await screen.findByRole('dialog', { name: 'Fusionar con entrada' });
    const select = within(dialog).getByRole('textbox', { name: 'Entrada' });
    await waitFor(() => expect(select).toBeEnabled());
    expect(select).toHaveValue('horarios · Horario de atención');
  });

  const motivos: Array<[string, KnowledgeGap['answered_entry'], string]> = [
    [
      'entrada desactivada',
      { id: 'e-2', title: '¿Dónde queda?', base: 'horarios', enabled: false, in_agent: true },
      'la entrada está desactivada',
    ],
    [
      'base fuera del agente',
      { id: 'e-2', title: '¿Dónde queda?', base: 'horarios', enabled: true, in_agent: false },
      'la base no está en el agente',
    ],
    [
      'entrada activa y en el agente',
      { id: 'e-2', title: '¿Dónde queda?', base: 'horarios', enabled: true, in_agent: true },
      'la búsqueda no la encontró: revisá la conversación',
    ],
    ['entrada borrada', null, 'la entrada ya no existe'],
  ];

  it.each(motivos)('un hueco que volvió muestra Volvió y el motivo (%s)', async (_name, answered_entry, motivo) => {
    const gap: KnowledgeGap = {
      ...GAP_ESTACIONAMIENTO,
      answered_at: '2026-12-21T16:00:00Z',
      answered_entry,
    };
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return gapsRoute(() => [gap])();
      }
      if (method === 'GET' && path.includes('/entries')) {
        return jsonResponse({ items: [], total: 0 });
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge?tab=pendientes',
    });
    await screen.findByText('¿Tienen estacionamiento?');
    expect(screen.getByText('Volvió')).toBeInTheDocument();
    if (answered_entry) {
      expect(
        screen.getByText(/Respondida el .* con «¿Dónde queda\?» \(horarios\)/),
      ).toBeInTheDocument();
    } else {
      expect(screen.getByText(/Respondida el /)).toBeInTheDocument();
      expect(screen.queryByText(/ con «/)).not.toBeInTheDocument();
    }
    expect(screen.getByText(new RegExp(motivo))).toBeInTheDocument();
  });
});
