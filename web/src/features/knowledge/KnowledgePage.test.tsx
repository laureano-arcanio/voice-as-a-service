import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppLayout } from '@/components/AppLayout';
import { CLIENT_USER, jsonResponse, renderWithProviders, ADMIN } from '@/test/render';
import { HomePage } from '@/features/onboarding/HomePage';
import type { KnowledgeBase, KnowledgeEntry, KnowledgeMedia } from './api';
import { KnowledgePage } from './KnowledgePage';

const BASE_PRECIOS: KnowledgeBase = {
  id: 'kb-precios',
  slug: 'precios',
  name: 'Precios',
  description: 'Lista de precios',
  revision: 3,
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

const ENTRY_CORTE: KnowledgeEntry = {
  id: 'e-1',
  base: 'precios',
  title: '¿Cuánto sale el corte?',
  content: 'Sale $ 10.000',
  enabled: true,
  source: 'manual',
  media_text: '',
  embedded: true,
  created_at: '2026-12-21T10:00:00Z',
  updated_at: '2026-12-21T10:00:00Z',
};

const ENTRY_PAGO: KnowledgeEntry = {
  id: 'e-2',
  base: 'precios',
  title: 'Formas de pago',
  content: 'Efectivo y tarjeta',
  enabled: false,
  source: 'import',
  media_text: '',
  embedded: false,
  created_at: '2026-12-20T10:00:00Z',
  updated_at: '2026-12-20T10:00:00Z',
};

const ENTRY_HORARIO: KnowledgeEntry = {
  id: 'e-3',
  base: 'horarios',
  title: '¿Cuál es el horario?',
  content: 'De lunes a viernes de 9 a 18',
  enabled: true,
  source: 'gap',
  media_text: '',
  embedded: true,
  created_at: '2026-12-19T10:00:00Z',
  updated_at: '2026-12-19T10:00:00Z',
};

const MEDIA_FOTO: KnowledgeMedia = {
  id: 'm-1',
  entry_id: 'e-1',
  tipo: 'imagen',
  mime: 'image/jpeg',
  description: 'La fachada',
  position: 0,
  width: 800,
  height: 600,
  duration_ms: null,
  bytes: 12_345,
  created_at: '2026-12-21T10:00:00Z',
};

const MEDIA_VIDEO: KnowledgeMedia = {
  id: 'm-2',
  entry_id: 'e-1',
  tipo: 'video',
  mime: 'video/mp4',
  description: 'Recorrido',
  position: 1,
  width: 720,
  height: 1280,
  duration_ms: 5_200,
  bytes: 234_567,
  created_at: '2026-12-21T10:01:00Z',
};

const plan = (knowledge = true, tierName = 'Sucursal', free = false) => ({
  client_id: 'c-1',
  tier_name: tierName,
  free,
  features: {
    knowledge: knowledge
      ? { enabled: true, reason: null }
      : { enabled: false, reason: 'Disponible en los planes Mostrador y Sucursal.' },
  },
});

const status = { has_agents: true };

type Call = { method: string; path: string; search: URLSearchParams; body: unknown };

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
      calls.push({ method: req.method, path: url.pathname, search: url.searchParams, body });
      return handler({ method: req.method, path: url.pathname, url, body }) ?? jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
  return calls;
}

const pageOf = (items: KnowledgeEntry[]) => ({ items, total: items.length });

function mockBaseApi(getBases: () => KnowledgeBase[]) {
  return mockApi(({ method, path, body }) => {
    if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
    if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
      return jsonResponse(getBases());
    }
    if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
      return jsonResponse({ items: [], total: 0, pending: 0 });
    }
    if (method === 'GET' && path.endsWith('/entries')) return jsonResponse(pageOf([ENTRY_CORTE]));
    if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-bases') {
      const b = body as { slug: string; name: string; description: string };
      return jsonResponse({ ...BASE_HORARIOS, id: 'kb-nueva', ...b }, 201);
    }
  });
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

describe('Conocimiento: entradas', () => {
  it('lista las entradas de la base, cambia de base y busca con q', async () => {
    const calls = mockApi(({ method, path, url }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS, BASE_HORARIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        const q = (url.searchParams.get('q') ?? '').toLowerCase();
        const items = [ENTRY_CORTE, ENTRY_PAGO].filter(
          (e) => !q || e.title.toLowerCase().includes(q) || e.content.toLowerCase().includes(q),
        );
        return jsonResponse(pageOf(items));
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases/horarios/entries') {
        return jsonResponse(pageOf([ENTRY_HORARIO]));
      }
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });

    expect(await screen.findByText('¿Cuánto sale el corte?')).toBeInTheDocument();
    expect(screen.getByText('Formas de pago')).toBeInTheDocument();
    expect(screen.getByText('Lista de precios')).toBeInTheDocument();
    expect(screen.getAllByText('Manual').length).toBeGreaterThan(0);
    expect(screen.getByText('Importada')).toBeInTheDocument();
    expect(screen.getByRole('switch', { name: 'Activar ¿Cuánto sale el corte?' })).toBeChecked();
    expect(screen.getByRole('switch', { name: 'Activar Formas de pago' })).not.toBeChecked();

    // Buscador: pide q a la API tras el debounce.
    await userEvent.type(screen.getByRole('textbox', { name: 'Buscar entradas' }), 'cuánto');
    await waitFor(() =>
      expect(calls.some((c) => c.path.endsWith('/precios/entries') && c.search.get('q') === 'cuánto')).toBe(true),
    );
    await waitFor(() => expect(screen.queryByText('Formas de pago')).not.toBeInTheDocument());
    expect(screen.getByText('¿Cuánto sale el corte?')).toBeInTheDocument();

    // Cambiar de base.
    await userEvent.click(screen.getByRole('textbox', { name: 'Base' }));
    await userEvent.click(await screen.findByRole('option', { name: 'Horarios (horarios)', hidden: true }));
    expect(await screen.findByText('¿Cuál es el horario?')).toBeInTheDocument();
    expect(screen.getByText('Días y horas de atención')).toBeInTheDocument();
  });

  it('crea y edita una entrada en modal, la activa/desactiva y la borra con confirmación', async () => {
    let entries = [ENTRY_CORTE, ENTRY_PAGO];
    const calls = mockApi(({ method, path, body }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        return jsonResponse(pageOf(entries));
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        const b = body as { title: string; content: string };
        const created: KnowledgeEntry = {
          ...ENTRY_CORTE,
          id: 'e-new',
          title: b.title,
          content: b.content,
          source: 'manual',
        };
        entries = [created, ...entries];
        return jsonResponse(created, 201);
      }
      if (method === 'PATCH' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries/e-1') {
        const b = body as { title?: string; content?: string; enabled?: boolean };
        entries = entries.map((e) => (e.id === 'e-1' ? { ...e, ...b } : e));
        return jsonResponse(entries.find((e) => e.id === 'e-1'));
      }
      if (method === 'DELETE' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries/e-2') {
        entries = entries.filter((e) => e.id !== 'e-2');
        return new Response(null, { status: 204 });
      }
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    expect(await screen.findByText('¿Cuánto sale el corte?')).toBeInTheDocument();

    // Alta.
    await userEvent.click(screen.getByRole('button', { name: 'Nueva entrada' }));
    let dialog = await screen.findByRole('dialog', { name: 'Nueva entrada' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Pregunta/ }), '¿Hacen envíos?');
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Respuesta' }), 'Sí, a todo el país.');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(
        calls.find(
          (c) =>
            c.method === 'POST' && c.path === '/api/v1/clients/c-1/knowledge-bases/precios/entries',
        )?.body,
      ).toEqual({ title: '¿Hacen envíos?', content: 'Sí, a todo el país.' }),
    );
    expect(await screen.findByText('¿Hacen envíos?')).toBeInTheDocument();

    // Edición.
    await userEvent.click(screen.getByRole('button', { name: 'Editar ¿Cuánto sale el corte?' }));
    dialog = await screen.findByRole('dialog', { name: 'Editar entrada' });
    const pregunta = within(dialog).getByRole('textbox', { name: /Pregunta/ });
    await userEvent.clear(pregunta);
    await userEvent.type(pregunta, '¿Cuánto cuesta el corte?');
    const respuesta = within(dialog).getByRole('textbox', { name: 'Respuesta' });
    await userEvent.clear(respuesta);
    await userEvent.type(respuesta, 'Sale $ 12.000');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(
        calls.find(
          (c) =>
            c.method === 'PATCH' &&
            c.path === '/api/v1/clients/c-1/knowledge-bases/precios/entries/e-1',
        )?.body,
      ).toEqual({ title: '¿Cuánto cuesta el corte?', content: 'Sale $ 12.000' }),
    );
    expect(await screen.findByText('¿Cuánto cuesta el corte?')).toBeInTheDocument();

    // Activar / desactivar.
    await userEvent.click(screen.getByRole('switch', { name: 'Activar ¿Cuánto cuesta el corte?' }));
    await waitFor(() =>
      expect(
        calls.find(
          (c) =>
            c.method === 'PATCH' &&
            c.path === '/api/v1/clients/c-1/knowledge-bases/precios/entries/e-1' &&
            (c.body as { enabled?: boolean }).enabled === false,
        ),
      ).toBeTruthy(),
    );

    // Borrar con confirmación.
    await userEvent.click(screen.getByRole('button', { name: 'Borrar Formas de pago' }));
    const confirm = await screen.findByRole('dialog');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === 'DELETE' &&
            c.path === '/api/v1/clients/c-1/knowledge-bases/precios/entries/e-2',
        ),
      ).toBe(true),
    );
    await waitFor(() => expect(screen.queryByText('Formas de pago')).not.toBeInTheDocument());
  });

  it('muestra y edita los medios de una entrada: miniatura, descripción, orden y borrar', async () => {
    let media: KnowledgeMedia[] = [MEDIA_FOTO, MEDIA_VIDEO];
    const calls = mockApi(({ method, path, body }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'GET' && path.endsWith('/precios/entries/e-1/media')) {
        return jsonResponse([...media].sort((a, b) => a.position - b.position));
      }
      if (method === 'PATCH' && path.startsWith('/api/v1/clients/c-1/knowledge-media/')) {
        const id = path.split('/').at(-1)!;
        const patch = body as { description?: string; position?: number };
        media = media.map((m) => (m.id === id ? { ...m, ...patch } : m));
        return jsonResponse(media.find((m) => m.id === id));
      }
      if (method === 'DELETE' && path.startsWith('/api/v1/clients/c-1/knowledge-media/')) {
        const id = path.split('/').at(-1)!;
        media = media.filter((m) => m.id !== id);
        return new Response(null, { status: 204 });
      }
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');
    await userEvent.click(screen.getByRole('button', { name: 'Editar ¿Cuánto sale el corte?' }));
    const dialog = await screen.findByRole('dialog', { name: 'Editar entrada' });

    // Miniaturas desde el archivo del panel.
    expect(await within(dialog).findByAltText('La fachada')).toHaveAttribute(
      'src',
      '/api/v1/clients/c-1/knowledge-media/m-1/file',
    );
    expect(within(dialog).getByLabelText('Recorrido')).toHaveAttribute(
      'src',
      '/api/v1/clients/c-1/knowledge-media/m-2/file',
    );

    // Descripción editable con guardado explícito.
    const desc = within(dialog).getByRole('textbox', { name: 'Descripción del medio 1' });
    expect(desc).toHaveValue('La fachada');
    await userEvent.clear(desc);
    expect(within(dialog).getByText('La descripción es obligatoria.')).toBeInTheDocument();
    expect(
      within(dialog).getByRole('button', { name: 'Guardar descripción del medio 1' }),
    ).toBeDisabled();
    await userEvent.type(desc, 'Fachada nueva');
    await userEvent.click(
      within(dialog).getByRole('button', { name: 'Guardar descripción del medio 1' }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === 'PATCH' &&
            c.path.endsWith('/knowledge-media/m-1') &&
            (c.body as { description?: string }).description === 'Fachada nueva',
        ),
      ).toBe(true),
    );

    // Orden: bajar la primera intercambia posiciones.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Bajar medio 1' }));
    await waitFor(() => {
      expect(
        calls.some(
          (c) =>
            c.method === 'PATCH' &&
            c.path.endsWith('/knowledge-media/m-2') &&
            (c.body as { position?: number }).position === 0,
        ),
      ).toBe(true);
      expect(
        calls.some(
          (c) =>
            c.method === 'PATCH' &&
            c.path.endsWith('/knowledge-media/m-1') &&
            (c.body as { position?: number }).position === 1,
        ),
      ).toBe(true);
    });
    await waitFor(() =>
      expect(within(dialog).getByRole('textbox', { name: 'Descripción del medio 1' })).toHaveValue(
        'Recorrido',
      ),
    );

    // Borrar el primero (el video), con confirmación.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Borrar medio 1' }));
    await userEvent.click(await screen.findByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'DELETE' && c.path.endsWith('/knowledge-media/m-2')),
      ).toBe(true),
    );
    await waitFor(() =>
      expect(
        within(dialog).getAllByRole('textbox', { name: /Descripción del medio/ }),
      ).toHaveLength(1),
    );
    expect(within(dialog).getByRole('textbox', { name: 'Descripción del medio 1' })).toHaveValue(
      'Fachada nueva',
    );
  });

  it('crea una entrada con una foto y un video y avisa si la subida falla después de crearla', async () => {
    await useNodeMultipart();
    let uploaded: KnowledgeMedia[] = [];
    const calls = mockApi(({ method, path, body }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        const b = body as { title: string; content: string };
        return jsonResponse(
          { ...ENTRY_CORTE, id: 'e-new', title: b.title, content: b.content, source: 'manual' },
          201,
        );
      }
      if (method === 'GET' && path.endsWith('/precios/entries/e-new/media')) {
        return jsonResponse(uploaded);
      }
      if (method === 'POST' && path.endsWith('/precios/entries/e-new/media')) {
        const b = body as { file: string; description: string };
        if (b.file === 'rechazo.mp4')
          return jsonResponse(
            { detail: 'El video tiene que ser H.264 y AAC.', code: 'media_invalid' },
            422,
          );
        const created: KnowledgeMedia = {
          ...MEDIA_FOTO,
          id: 'm-new',
          entry_id: 'e-new',
          description: b.description,
          bytes: 3,
        };
        uploaded = [...uploaded, created];
        return jsonResponse(created, 201);
      }
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');
    await userEvent.click(screen.getByRole('button', { name: 'Nueva entrada' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva entrada' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Pregunta/ }), '¿Hacen envíos?');

    const foto = testFile('foto.jpg', 'image/jpeg');
    const video = testFile('rechazo.mp4', 'video/mp4');
    fireEvent.drop(within(dialog).getByRole('region', { name: 'Agregar fotos y videos' }), {
      dataTransfer: { files: [foto, video] },
    });

    // Sin descripción no se crea la entrada.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    expect(
      await within(dialog).findByText('Completá la descripción de cada archivo.'),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByText('La descripción es obligatoria.')).toHaveLength(2);
    expect(
      calls.some((c) => c.method === 'POST' && c.path.endsWith('/entries')),
    ).toBe(false);

    await userEvent.type(
      within(dialog).getByRole('textbox', { name: 'Descripción de foto.jpg' }),
      'La fachada',
    );
    await userEvent.type(
      within(dialog).getByRole('textbox', { name: 'Descripción de rechazo.mp4' }),
      'Un video',
    );
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }));

    expect(
      await within(dialog).findByText(
        /La entrada se creó, pero no se pudo subir rechazo\.mp4: El video tiene que ser H\.264 y AAC\./,
      ),
    ).toBeInTheDocument();
    const mediaPosts = calls.filter(
      (c) => c.method === 'POST' && c.path.endsWith('/precios/entries/e-new/media'),
    );
    expect(mediaPosts).toHaveLength(2);
    expect(mediaPosts[0]!.body).toMatchObject({ description: 'La fachada' });
    expect((mediaPosts[0]!.body as { file: string }).file).toBe('foto.jpg');
    expect(mediaPosts[1]!.body).toMatchObject({ description: 'Un video' });
    expect((mediaPosts[1]!.body as { file: string }).file).toBe('rechazo.mp4');
    // El subido se ve en la lista de la entrada ya creada; el rechazado sigue pendiente.
    expect(await within(dialog).findByAltText('La fachada')).toBeInTheDocument();
    expect(
      within(dialog).getByRole('textbox', { name: 'Descripción de rechazo.mp4' }),
    ).toBeInTheDocument();
    expect(
      calls.find((c) => c.method === 'POST' && c.path.endsWith('/entries'))?.body,
    ).toEqual({ title: '¿Hacen envíos?', content: '' });
  });

  it('limita a 5 los archivos que se agregan a una entrada', async () => {
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');
    await userEvent.click(screen.getByRole('button', { name: 'Nueva entrada' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva entrada' });
    const files = Array.from({ length: 6 }, (_, i) => testFile(`foto-${i}.jpg`, 'image/jpeg'));
    fireEvent.drop(within(dialog).getByRole('region', { name: 'Agregar fotos y videos' }), {
      dataTransfer: { files },
    });
    expect(
      await within(dialog).findByText('Se agregaron 5: hasta 5 fotos y videos por entrada.'),
    ).toBeInTheDocument();
    expect(within(dialog).getAllByRole('textbox', { name: /^Descripción de foto-/ })).toHaveLength(5);
  });

  it('importa un CSV y muestra los errores por fila', async () => {
    const calls = mockApi(({ method, path, body }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'POST' && path.endsWith('/precios/entries/import')) {
        return jsonResponse({
          created: 1,
          errors: [{ row: 2, message: 'La pregunta (título) no puede estar vacía' }],
        });
      }
      void body;
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');

    await userEvent.click(screen.getByRole('button', { name: 'Importar CSV' }));
    const dialog = await screen.findByRole('dialog', { name: /Importar entradas en precios/ });
    const csv = 'pregunta,respuesta\n¿Hacen envíos?,Sí, a todo el país.';
    await userEvent.click(within(dialog).getByLabelText('Entradas (CSV)'));
    await userEvent.paste(csv);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Importar' }));
    await waitFor(() =>
      expect(
        calls.find((c) => c.method === 'POST' && c.path.endsWith('/precios/entries/import'))?.body,
      ).toEqual({ csv }),
    );
    expect(await within(dialog).findByText('Se importó 1 entrada.')).toBeInTheDocument();
    expect(within(dialog).getByText('La pregunta (título) no puede estar vacía')).toBeInTheDocument();
    expect(within(dialog).getByText('2')).toBeInTheDocument();
  });

  it('un CSV subido en cp1252 llega con las tildes', async () => {
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      return undefined;
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');
    await userEvent.click(screen.getByRole('button', { name: 'Importar CSV' }));
    const dialog = await screen.findByRole('dialog', { name: /Importar entradas en precios/ });
    // "Teléfono" en cp1252: no es UTF-8 válido (0xe9).
    const bytes = new Uint8Array([0x54, 0x65, 0x6c, 0xe9, 0x66, 0x6f, 0x6e, 0x6f]);
    const file = new File([bytes], 'datos.csv', { type: 'text/csv' });
    const input = dialog.querySelector('input[type=file]') as HTMLInputElement;
    await userEvent.upload(input, file);
    await waitFor(() =>
      expect(within(dialog).getByLabelText('Entradas (CSV)')).toHaveValue('Teléfono'),
    );
  });

  it('prueba la búsqueda con puntajes y muestra el motivo si no se pudo buscar', async () => {
    let ok = true;
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') {
        return jsonResponse([BASE_PRECIOS]);
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases/precios/entries') {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge/search') {
        if (!ok) {
          return jsonResponse({
            results: [],
            ok: false,
            reason: 'sin modelo de embeddings',
          });
        }
        return jsonResponse({
          results: [
            {
              entry_id: 'e-1',
              base: 'precios',
              title: '¿Cuánto sale el corte?',
              content: 'Sale $ 10.000',
              semantic_score: null,
              lexical_score: 0.8,
              score: 0.016,
              media: [
                {
                  id: 'm-1',
                  tipo: 'imagen',
                  descripcion: 'La fachada',
                  url: '/api/v1/clients/c-1/knowledge-media/m-1/file',
                },
                {
                  id: 'm-2',
                  tipo: 'video',
                  descripcion: 'Recorrido',
                  url: '/api/v1/clients/c-1/knowledge-media/m-2/file',
                },
              ],
            },
          ],
          ok: true,
          reason: null,
        });
      }
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');

    await userEvent.click(screen.getByRole('button', { name: 'Probar búsqueda' }));
    const dialog = await screen.findByRole('dialog', { name: 'Probar búsqueda' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Consulta' }), 'cuánto sale');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Buscar' }));
    await waitFor(() =>
      expect(
        calls.find((c) => c.method === 'POST' && c.path.endsWith('/knowledge/search'))?.body,
      ).toEqual({ query: 'cuánto sale', max_results: 3, channel: 'webchat' }),
    );
    expect(within(dialog).getByText('Puntaje 0,016')).toBeInTheDocument();
    expect(within(dialog).getByText(/Semántica:/)).toBeInTheDocument();
    expect(within(dialog).getByText('¿Cuánto sale el corte?')).toBeInTheDocument();
    // Miniaturas con la URL del archivo que devuelve la API.
    expect(within(dialog).getByAltText('La fachada')).toHaveAttribute(
      'src',
      '/api/v1/clients/c-1/knowledge-media/m-1/file',
    );
    expect(within(dialog).getByLabelText('Recorrido')).toHaveAttribute(
      'src',
      '/api/v1/clients/c-1/knowledge-media/m-2/file',
    );

    ok = false;
    await userEvent.click(within(dialog).getByRole('button', { name: 'Buscar' }));
    expect(
      await within(dialog).findByText('No se pudo buscar: sin modelo de embeddings'),
    ).toBeInTheDocument();
  });

  it('crea y borra bases solo como Admin; un Usuario no ve las acciones de base', async () => {
    let bases = [BASE_PRECIOS];
    const calls = mockApi(({ method, path, body }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') return jsonResponse(bases);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'POST' && path === '/api/v1/clients/c-1/knowledge-bases') {
        const b = body as { slug: string; name: string; description: string };
        const created: KnowledgeBase = {
          ...BASE_HORARIOS,
          id: 'kb-envios',
          slug: b.slug,
          name: b.name,
          description: b.description,
        };
        bases = [...bases, created];
        return jsonResponse(created, 201);
      }
      if (method === 'DELETE' && path === '/api/v1/clients/c-1/knowledge-bases/precios') {
        bases = bases.filter((b) => b.slug !== 'precios');
        return new Response(null, { status: 204 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/envios/entries')) {
        return jsonResponse(pageOf([]));
      }
    });
    const { unmount } = renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');
    expect(screen.getByRole('button', { name: 'Nueva base' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Borrar base' })).toBeEnabled();

    await userEvent.click(screen.getByRole('button', { name: 'Nueva base' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva base' });
    const nombre = within(dialog).getByRole('textbox', { name: /^Nombre/ });
    expect(nombre).toHaveAttribute('data-autofocus');
    expect(within(dialog).getAllByRole('textbox')[0]).toBe(nombre);
    await userEvent.type(nombre, 'Envíos');
    expect(within(dialog).getByRole('textbox', { name: /Identificador/ })).toHaveValue('envios');
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Descripción' }), 'Zonas de entrega');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear base' }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST' && c.path.endsWith('/knowledge-bases'))?.body).toEqual({
        slug: 'envios',
        name: 'Envíos',
        description: 'Zonas de entrega',
      }),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() =>
      expect(screen.getByRole('textbox', { name: 'Base' })).toHaveValue('Envíos (envios)'),
    );
    unmount();

    // Borrar base (en una pantalla nueva: la primera base es precios).
    const calls2 = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') return jsonResponse([BASE_PRECIOS]);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'DELETE' && path.endsWith('/knowledge-bases/precios')) {
        return new Response(null, { status: 204 });
      }
    });
    const { unmount: unmount2 } = renderWithProviders(<KnowledgePage />, {
      me: CLIENT_USER,
      path: '/knowledge',
    });
    await screen.findByText('¿Cuánto sale el corte?');
    await userEvent.click(screen.getByRole('button', { name: 'Borrar base' }));
    const confirm = await screen.findByRole('dialog');
    await userEvent.click(within(confirm).getByRole('button', { name: 'Borrar' }));
    await waitFor(() =>
      expect(
        calls2.some((c) => c.method === 'DELETE' && c.path.endsWith('/knowledge-bases/precios')),
      ).toBe(true),
    );
    unmount2();

    // Usuario no admin: lee y edita entradas, pero no ve crear ni borrar base.
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') return jsonResponse([BASE_PRECIOS]);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
    });
    renderWithProviders(<KnowledgePage />, {
      me: { ...CLIENT_USER, client_role: 'user' },
      path: '/knowledge',
    });
    expect(await screen.findByText('¿Cuánto sale el corte?')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nueva base' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Borrar base' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Nueva entrada' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Editar ¿Cuánto sale el corte?' })).toBeInTheDocument();
  });

  it('en soporte la escritura queda habilitada (D2)', async () => {
    const calls = mockApi(({ method, path, body }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') return jsonResponse([BASE_PRECIOS]);
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 0 });
      }
      if (method === 'GET' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse(pageOf([ENTRY_CORTE]));
      }
      if (method === 'POST' && path.endsWith('/knowledge-bases/precios/entries')) {
        return jsonResponse({ ...ENTRY_CORTE, id: 'e-new', ...(body as object) }, 201);
      }
    });
    const support = {
      ...ADMIN,
      role: 'client' as const,
      client_id: 'c-1',
      client_name: 'Acme',
      support: true,
      client_role: 'admin' as const,
    };
    renderWithProviders(<KnowledgePage />, { me: support, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');
    expect(screen.queryByText(/no incluye/)).toBeNull();
    expect(screen.getByRole('button', { name: 'Nueva base' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Nueva entrada' })).toBeEnabled();
    await userEvent.click(screen.getByRole('button', { name: 'Nueva entrada' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva entrada' });
    await userEvent.type(within(dialog).getByRole('textbox', { name: /Pregunta/ }), '¿Abren feriados?');
    await userEvent.type(within(dialog).getByRole('textbox', { name: 'Respuesta' }), 'No.');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar' }));
    await waitFor(() =>
      expect(
        calls.some(
          (c) =>
            c.method === 'POST' &&
            c.path === '/api/v1/clients/c-1/knowledge-bases/precios/entries',
        ),
      ).toBe(true),
    );
  });

  it('crea una base autogenerando el identificador desde el nombre, con sufijo si ya existe', async () => {
    const calls = mockBaseApi(() => [BASE_PRECIOS]);
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');

    await userEvent.click(screen.getByRole('button', { name: 'Nueva base' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva base' });
    const inputs = within(dialog).getAllByRole('textbox');
    expect(inputs[0]).toHaveAccessibleName(/^Nombre/);
    expect(inputs[1]).toHaveAccessibleName(/Identificador/);
    expect(inputs[2]).toHaveAccessibleName('Descripción');
    const nombre = within(dialog).getByRole('textbox', { name: /^Nombre/ });
    const identificador = within(dialog).getByRole('textbox', { name: /Identificador/ });
    const crear = within(dialog).getByRole('button', { name: 'Crear base' });

    // Nombre vacío: sin identificador y no se puede crear.
    expect(identificador).toHaveValue('');
    expect(crear).toBeDisabled();

    // Tildes y espacios.
    fireEvent.change(nombre, { target: { value: 'Preguntas frecuentes' } });
    expect(identificador).toHaveValue('preguntas_frecuentes');
    fireEvent.change(nombre, { target: { value: 'Envíos y devoluciones' } });
    expect(identificador).toHaveValue('envios_y_devoluciones');

    // Colisión con una base existente: sufijo _2.
    fireEvent.change(nombre, { target: { value: 'Precios' } });
    expect(identificador).toHaveValue('precios_2');

    // Empieza con dígito, queda de 1 caracter o no tiene caracteres válidos.
    fireEvent.change(nombre, { target: { value: '3 Sucursales' } });
    expect(identificador).toHaveValue('b_3_sucursales');
    fireEvent.change(nombre, { target: { value: 'A' } });
    expect(identificador).toHaveValue('a_');
    fireEvent.change(nombre, { target: { value: '¡¡¡' } });
    expect(identificador).toHaveValue('base');
    expect((identificador as HTMLInputElement).value).toMatch(/^[a-z][a-z0-9_]{1,63}$/);

    // Límite de 64, sin guion bajo al final.
    fireEvent.change(nombre, { target: { value: `${'x'.repeat(63)} y` } });
    expect(identificador).toHaveValue('x'.repeat(63));
    expect((identificador as HTMLInputElement).value).toMatch(/^[a-z][a-z0-9_]{1,63}$/);

    // Vaciar el nombre vuelve a dejar el identificador vacío y deshabilita crear.
    fireEvent.change(nombre, { target: { value: '' } });
    expect(identificador).toHaveValue('');
    expect(crear).toBeDisabled();

    // Crear con el identificador autogenerado.
    fireEvent.change(nombre, { target: { value: 'Preguntas frecuentes' } });
    await userEvent.click(crear);
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST' && c.path.endsWith('/knowledge-bases'))?.body).toEqual({
        slug: 'preguntas_frecuentes',
        name: 'Preguntas frecuentes',
        description: '',
      }),
    );
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('respeta el identificador editado a mano y valida el formato', async () => {
    const calls = mockBaseApi(() => [BASE_PRECIOS]);
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    await screen.findByText('¿Cuánto sale el corte?');

    await userEvent.click(screen.getByRole('button', { name: 'Nueva base' }));
    const dialog = await screen.findByRole('dialog', { name: 'Nueva base' });
    const nombre = within(dialog).getByRole('textbox', { name: /^Nombre/ });
    const identificador = within(dialog).getByRole('textbox', { name: /Identificador/ });
    const crear = within(dialog).getByRole('button', { name: 'Crear base' });

    fireEvent.change(nombre, { target: { value: 'Horarios' } });
    expect(identificador).toHaveValue('horarios');
    fireEvent.change(identificador, { target: { value: 'mi_base' } });
    fireEvent.change(nombre, { target: { value: 'Otra cosa' } });
    expect(identificador).toHaveValue('mi_base');

    // Identificador inválido: muestra el error y deshabilita crear.
    fireEvent.change(identificador, { target: { value: 'Mal Slug' } });
    expect(
      within(dialog).getByText(/Minúsculas, números y _, empezando con letra/),
    ).toBeInTheDocument();
    expect(crear).toBeDisabled();
    fireEvent.change(identificador, { target: { value: '' } });
    expect(crear).toBeDisabled();

    // Válido editado a mano: se respeta aunque cambie el nombre.
    fireEvent.change(identificador, { target: { value: 'mi_base' } });
    fireEvent.change(nombre, { target: { value: 'Otra cosa distinta' } });
    expect(identificador).toHaveValue('mi_base');
    expect(crear).toBeEnabled();
    fireEvent.change(within(dialog).getByRole('textbox', { name: 'Descripción' }), {
      target: { value: 'Lo que sea' },
    });
    await userEvent.click(crear);
    await waitFor(() =>
      expect(calls.find((c) => c.method === 'POST' && c.path.endsWith('/knowledge-bases'))?.body).toEqual({
        slug: 'mi_base',
        name: 'Otra cosa distinta',
        description: 'Lo que sea',
      }),
    );
  });

  it('sin la función en el plan muestra el aviso y bloquea la pantalla', async () => {
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') {
        return jsonResponse(plan(false, 'Free', true));
      }
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-bases') return jsonResponse([]);
    });
    renderWithProviders(<KnowledgePage />, { me: CLIENT_USER, path: '/knowledge' });
    expect(await screen.findByText('Tu plan Free no incluye la base de conocimiento.')).toBeInTheDocument();
    expect(screen.getByText('Disponible en los planes Mostrador y Sucursal.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Mejorar mi plan' })).toHaveAttribute('href', '/plan');
    expect(screen.getByRole('button', { name: 'Crear base' })).toBeDisabled();
    expect(calls.some((c) => c.path.endsWith('/knowledge-gaps'))).toBe(false);
  });
});

describe('Conocimiento: menú e Inicio', () => {
  it('muestra el contador en el menú y la tarjeta en Inicio solo con la función en el plan', async () => {
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/onboarding') return jsonResponse(status);
      if (method === 'GET' && path === '/api/v1/agents') return jsonResponse([]);
      if (method === 'GET' && path === '/api/v1/calls') return jsonResponse({ items: [], total: 0 });
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 2 });
      }
    });
    renderWithProviders(<HomePage />, { me: CLIENT_USER, path: '/inicio' });
    expect(await screen.findByText('Conocimiento')).toBeInTheDocument();
    expect(await screen.findByText('2')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Revisar pendientes' })).toHaveAttribute(
      'href',
      '/knowledge?tab=pendientes',
    );
  });

  it('sin la función en el plan no pide pendientes ni muestra la tarjeta', async () => {
    const calls = mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') {
        return jsonResponse(plan(false, 'Free', true));
      }
      if (method === 'GET' && path === '/api/v1/onboarding') return jsonResponse(status);
      if (method === 'GET' && path === '/api/v1/agents') return jsonResponse([]);
      if (method === 'GET' && path === '/api/v1/calls') return jsonResponse({ items: [], total: 0 });
    });
    renderWithProviders(<HomePage />, { me: CLIENT_USER, path: '/inicio' });
    await waitFor(() => expect(calls.some((c) => c.path === '/api/v1/plan/features')).toBe(true));
    await waitFor(() => expect(screen.queryByText('Conocimiento')).toBeNull());
    expect(calls.some((c) => c.path.endsWith('/knowledge-gaps'))).toBe(false);
  });

  it('el menú muestra el contador de pendientes con la función en el plan', async () => {
    mockApi(({ method, path }) => {
      if (method === 'GET' && path === '/api/v1/plan/features') return jsonResponse(plan());
      if (method === 'GET' && path === '/api/v1/onboarding') return jsonResponse(status);
      if (method === 'GET' && path === '/api/v1/auth/welcome') return jsonResponse({ seen: true });
      if (method === 'GET' && path === '/api/v1/clients/c-1/knowledge-gaps') {
        return jsonResponse({ items: [], total: 0, pending: 3 });
      }
    });
    renderWithProviders(<></>, {
      me: CLIENT_USER,
      path: '/knowledge',
      routes: [
        {
          path: '/',
          element: <AppLayout />,
          children: [{ path: 'knowledge', element: <p>Panel</p> }],
        },
      ],
    });
    expect(await screen.findByText('Panel')).toBeInTheDocument();
    const link = await screen.findByRole('link', { name: /Conocimiento/ });
    await waitFor(() => expect(within(link).getByText('3')).toBeInTheDocument());
  });
});
