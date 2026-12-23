import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ADMIN, jsonResponse, renderWithProviders } from '@/test/render';
import type {
  InferenceModel,
  InferenceReindexPreview,
  InferenceServer,
  ServerClient,
} from './api';
import { AdminLlmPage } from './AdminLlmPage';

const NOW = '2026-12-02T12:00:00Z';

const OWN: InferenceServer = {
  id: 'srv-own',
  name: 'vLLM propio',
  kind: 'openai_compatible',
  base_url: 'http://vllm-llm:8000/v1',
  last4: '',
  has_key: false,
  restricted: false,
  affinity: true,
  retries: 2,
  timeout: 30,
  enabled: true,
  created_at: NOW,
  updated_at: NOW,
};

const OPENROUTER: InferenceServer = {
  id: 'srv-or',
  name: 'OpenRouter Atentina',
  kind: 'openrouter',
  base_url: 'https://openrouter.ai/api/v1',
  last4: '9f2a',
  has_key: true,
  restricted: true,
  affinity: false,
  retries: 0,
  timeout: 30,
  enabled: true,
  created_at: NOW,
  updated_at: NOW,
};

const QWEN: InferenceModel = {
  id: 'm-qwen',
  slug: 'atentina-conversational-v1',
  label: 'Qwen 3.5 9B',
  description: '',
  server_id: 'srv-own',
  model: 'RedHatAI/Qwen3.5-9B-quantized.w4a16',
  task: 'chat',
  provider: null,
  reasoning: 'template',
  params: ['temperature', 'top_p', 'max_tokens'],
  defaults: { temperature: 0.7, top_p: 0.8, max_tokens: 128 },
  thinking_defaults: {},
  query_prefix: '',
  is_default: true,
  enabled: true,
  last_test_at: NOW,
  last_test_ok: true,
  last_test_detail: 'json_schema · 320 ms',
  used_by: 4,
  created_at: NOW,
  updated_at: NOW,
};

const GLM: InferenceModel = {
  id: 'm-glm',
  slug: 'glm-5.3-flash',
  label: 'GLM 5.3 Flash',
  description: '',
  server_id: 'srv-or',
  model: 'z-ai/glm-5.3-flash',
  task: 'chat',
  provider: null,
  reasoning: 'effort',
  params: ['temperature', 'top_p', 'max_tokens', 'reasoning_effort'],
  defaults: {},
  thinking_defaults: {},
  query_prefix: '',
  is_default: false,
  enabled: true,
  last_test_at: null,
  last_test_ok: null,
  last_test_detail: '',
  used_by: 0,
  created_at: NOW,
  updated_at: NOW,
};

/** Otro modelo del servidor propio, no predeterminado: puede pasar a serlo. */
const QWEN_QA: InferenceModel = {
  ...GLM,
  id: 'm-qa',
  slug: 'qwen-qa',
  label: 'Qwen QA',
  server_id: 'srv-own',
  model: 'model-a',
  reasoning: 'template',
  params: ['temperature'],
};

/** El default de embeddings: puede vivir en OpenRouter (restringido) y lleva el avance del reindexado. */
const EMB: InferenceModel = {
  ...GLM,
  id: 'm-emb',
  slug: 'atentina-embeddings-v1',
  label: 'Embeddings Atentina',
  server_id: 'srv-or',
  model: 'qwen/qwen3-embedding-8b',
  task: 'embedding',
  provider: null,
  reasoning: 'none',
  params: [],
  defaults: {},
  thinking_defaults: {},
  query_prefix: 'Instruct: Given a customer question, retrieve the knowledge base entries that answer it\nQuery: ',
  is_default: true,
  enabled: true,
  last_test_at: NOW,
  last_test_ok: true,
  last_test_detail: '4096 dimensiones · 180 ms',
  used_by: 0,
  index: { done: 12000, total: 12000 },
};

/** Otro modelo de embeddings, no predeterminado y sin probar. */
const EMB_QA: InferenceModel = {
  ...EMB,
  id: 'm-emb2',
  slug: 'qa-embeddings',
  label: 'Embeddings QA',
  model: 'qwen/qwen3-embedding-4b',
  query_prefix: '',
  is_default: false,
  last_test_at: null,
  last_test_ok: null,
  last_test_detail: '',
  index: null,
};

const PARAMS = {
  local_model: 'RedHatAI/Qwen3.5-9B-quantized.w4a16',
  local_defaults: { temperature: 0.7 },
  providers: [
    {
      kind: 'vllm',
      label: 'Servidor propio (local)',
      params: [
        { name: 'temperature', label: 'Temperatura', type: 'number', minimum: 0, maximum: 2, choices: [], hint: '' },
        { name: 'max_tokens', label: 'Máximo de tokens de salida', type: 'int', minimum: 1, choices: [], hint: '' },
      ],
    },
    {
      kind: 'openai_compatible',
      label: 'OpenAI compatible',
      params: [
        { name: 'temperature', label: 'Temperatura', type: 'number', minimum: 0, maximum: 2, choices: [], hint: '' },
        { name: 'max_tokens', label: 'Máximo de tokens de salida', type: 'int', minimum: 1, choices: [], hint: '' },
      ],
    },
    {
      kind: 'openrouter',
      label: 'OpenRouter',
      params: [
        { name: 'temperature', label: 'Temperatura', type: 'number', minimum: 0, maximum: 2, choices: [], hint: '' },
        {
          name: 'reasoning_effort',
          label: 'Esfuerzo de razonamiento',
          type: 'choice',
          choices: ['low', 'medium', 'high'],
          hint: '',
        },
      ],
    },
  ],
  models: [],
};

interface Call {
  method: string;
  path: string;
  query: string;
  body: unknown;
}

const DEFAULT_PREVIEW: InferenceReindexPreview = {
  entries: 3400,
  gaps: 12,
  tokens: 120000,
  cost_usd: 0.12,
};

function mockApi({
  models = [QWEN, GLM, QWEN_QA, EMB, EMB_QA] as InferenceModel[],
  clients = [] as ServerClient[],
  preview = DEFAULT_PREVIEW,
  onModels,
}: {
  models?: InferenceModel[];
  clients?: ServerClient[];
  preview?: InferenceReindexPreview;
  onModels?: (get: number) => InferenceModel[] | null;
} = {}) {
  const calls: Call[] = [];
  const servers = [OWN, OPENROUTER];
  let modelRows = [...models];
  let enabled: ServerClient[] = [...clients];
  let modelGets = 0;

  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      const url = new URL(req.url);
      const body = req.method === 'GET' ? null : await req.clone().json().catch(() => null);
      calls.push({ method: req.method, path: url.pathname, query: url.search, body });
      const key = `${req.method} ${url.pathname}`;

      if (key === 'GET /api/v1/admin/llm-servers') return jsonResponse(servers);
      if (key === 'GET /api/v1/admin/llm-models') {
        modelGets += 1;
        const next = onModels?.(modelGets);
        if (next) modelRows = next;
        return jsonResponse(modelRows);
      }
      if (key === 'GET /api/v1/llm/params') return jsonResponse(PARAMS);
      if (key === 'GET /api/v1/clients')
        return jsonResponse([
          { id: 'c-1', name: 'La Estrella' },
          { id: 'c-2', name: 'Otro cliente' },
        ]);
      if (key === 'GET /api/v1/llm/openrouter-providers') return jsonResponse([]);
      const previewMatch = /^\/api\/v1\/admin\/llm-models\/([^/]+)\/reindex-preview$/.exec(url.pathname);
      if (req.method === 'GET' && previewMatch) return jsonResponse(preview);
      const modelTest = /^\/api\/v1\/admin\/llm-models\/([^/]+)\/test$/.exec(url.pathname);
      if (req.method === 'POST' && modelTest) {
        const id = modelTest[1];
        let tested: InferenceModel | undefined;
        modelRows = modelRows.map((m) => {
          if (m.id !== id) return m;
          tested = {
            ...m,
            last_test_at: NOW,
            last_test_ok: true,
            last_test_detail: m.task === 'embedding' ? '4096 dimensiones · 180 ms' : 'json_schema · 320 ms',
          };
          return tested;
        });
        return jsonResponse(tested ?? { ...GLM, id });
      }
      if (key === 'POST /api/v1/admin/llm-servers/test' || key.endsWith('/test') && req.method === 'POST') {
        if (url.pathname === '/api/v1/admin/llm-servers/srv-own/test')
          return jsonResponse({ ok: true, detail: '2 modelos', models: ['model-a', 'model-b'] });
        return jsonResponse({ ok: true, detail: 'json_schema · 300 ms', models: [] });
      }
      if (key === 'POST /api/v1/admin/llm-servers') {
        const created = { ...OWN, id: 'srv-new', name: (body as { name: string }).name };
        return jsonResponse(created, 201);
      }
      if (key === 'POST /api/v1/admin/llm-models') {
        const created = { ...GLM, id: 'm-new', ...(body as object) };
        return jsonResponse(created, 201);
      }
      if (key.startsWith('PATCH /api/v1/admin/llm-models/')) {
        const id = url.pathname.split('/').pop()!;
        const patch = body as Partial<InferenceModel>;
        const task = modelRows.find((m) => m.id === id)?.task;
        modelRows = modelRows.map((m) =>
          m.id === id
            ? { ...m, ...patch }
            : patch.is_default && m.task === task
              ? { ...m, is_default: false }
              : m,
        );
        return jsonResponse(modelRows.find((m) => m.id === id)!);
      }
      if (key === 'GET /api/v1/admin/llm-servers/srv-or/clients') return jsonResponse(enabled);
      if (key.startsWith('PUT /api/v1/admin/llm-servers/srv-or/clients/')) {
        const clientId = url.pathname.split('/').pop()!;
        const apiKey = (body as { api_key?: string | null }).api_key;
        const row: ServerClient = {
          client_id: clientId,
          name: clientId === 'c-1' ? 'La Estrella' : 'Otro cliente',
          last4: apiKey ? apiKey.slice(-4) : '',
          has_own_key: !!apiKey,
          created_at: NOW,
          updated_at: NOW,
        };
        enabled = [...enabled.filter((c) => c.client_id !== clientId), row];
        return jsonResponse(row);
      }
      return jsonResponse({ detail: 'no mock', code: 'no_mock' }, 404);
    }),
  );
  return calls;
}

afterEach(() => vi.unstubAllGlobals());

describe('AdminLlmPage', () => {
  it('lista servidores y modelos, con la key solo en …last4 y un solo predeterminado', async () => {
    mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN, path: '/admin/llm' });
    expect((await screen.findAllByText('vLLM propio')).length).toBeGreaterThan(0);
    expect(screen.getByText('…9f2a')).toBeInTheDocument();
    expect(screen.getByText('Qwen 3.5 9B')).toBeInTheDocument();
    expect(screen.getByText('atentina-conversational-v1')).toBeInTheDocument();
    expect(screen.getByText('Predeterminado')).toBeInTheDocument();
    expect(screen.getAllByText('Predeterminado')).toHaveLength(1);
    // Los modelos de OpenRouter no son de todos: el servidor lo dice.
    expect(screen.getByText('Restringido')).toBeInTheDocument();
    expect(screen.getByText('clave interna')).toBeInTheDocument();
  });

  it('crea un servidor y manda la key una sola vez', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo servidor/ }));
    const dialog = await screen.findByRole('dialog');
    await userEvent.type(within(dialog).getByLabelText(/Nombre/), 'vLLM dos');
    await userEvent.type(within(dialog).getByLabelText(/URL base/), 'http://vllm-llm:8000/v1');
    await userEvent.type(within(dialog).getByLabelText(/API key/), 'sk-interna-qa-4321');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear servidor' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-servers')).toBe(true));
    const created = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-servers')!;
    expect(created.body).toEqual({
      name: 'vLLM dos',
      kind: 'openai_compatible',
      base_url: 'http://vllm-llm:8000/v1',
      api_key: 'sk-interna-qa-4321',
      affinity: false,
      retries: 0,
      timeout: 30,
    });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('crea un modelo con slug, el id que sirve el servidor y un valor por defecto', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo modelo/ }));
    const dialog = await screen.findByRole('dialog');
    // Al abrir lee los modelos que sirve el servidor.
    await waitFor(() =>
      expect(calls.some((c) => c.path === '/api/v1/admin/llm-servers/srv-own/test')).toBe(true),
    );
    await userEvent.type(within(dialog).getByLabelText(/Slug/), 'qwen-qa');
    await userEvent.type(within(dialog).getByLabelText(/Nombre/), 'Qwen QA');
    await userEvent.type(within(dialog).getByLabelText(/Modelo en el servidor/), 'model-a');
    // Parámetros aceptados: la temperatura, y su valor por defecto.
    await userEvent.click(within(dialog).getByLabelText(/Parámetros aceptados/));
    await userEvent.click(await screen.findByRole('option', { name: 'Temperatura', hidden: true }));
    await userEvent.click(within(dialog).getByRole('button', { name: /Valores por defecto/ }));
    const temp = await within(dialog).findByRole('textbox', { name: 'Temperatura' });
    await userEvent.type(temp, '0.5');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear modelo' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-models')).toBe(true));
    const created = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-models')!;
    expect(created.body).toMatchObject({
      slug: 'qwen-qa',
      label: 'Qwen QA',
      server_id: 'srv-own',
      model: 'model-a',
      reasoning: 'none',
      params: ['temperature'],
      defaults: { temperature: 0.5 },
      is_default: false,
      enabled: true,
      provider: null,
    });
  });

  it('el predeterminado no se desmarca: se cambia marcando otro y queda uno solo', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    // El actual: su switch está deshabilitado.
    const qwenRow = (await screen.findByText('Qwen 3.5 9B')).closest('tr')!;
    await userEvent.click(within(qwenRow).getByRole('button', { name: 'Editar' }));
    let dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('switch', { name: /Predeterminado/ })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // Uno de un servidor restringido tampoco puede serlo.
    const glmRow = (await screen.findByText('GLM 5.3 Flash')).closest('tr')!;
    await userEvent.click(within(glmRow).getByRole('button', { name: 'Editar' }));
    dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByRole('switch', { name: /Predeterminado/ })).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('button', { name: 'Cancelar' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());

    // Uno del servidor propio sí, y queda uno solo.
    const qaRow = (await screen.findByText('Qwen QA')).closest('tr')!;
    await userEvent.click(within(qaRow).getByRole('button', { name: 'Editar' }));
    dialog = await screen.findByRole('dialog');
    await userEvent.click(within(dialog).getByRole('switch', { name: /Predeterminado/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'PATCH' && c.path === '/api/v1/admin/llm-models/m-qa')).toBe(true),
    );
    const patch = calls.find((c) => c.method === 'PATCH')!;
    expect(patch.body).toMatchObject({ is_default: true, provider: null });
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
    await waitFor(() => {
      expect(screen.getAllByText('Predeterminado')).toHaveLength(1);
    });
    expect(screen.getByText('Predeterminado').closest('tr')).toHaveTextContent('Qwen QA');
  });

  it('habilita un cliente con y sin key propia y solo muestra …last4', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    const orRow = (await screen.findAllByText('OpenRouter Atentina'))[0].closest('tr')!;
    await userEvent.click(within(orRow).getByRole('button', { name: 'Clientes' }));
    const dialog = await screen.findByRole('dialog');
    expect(
      await within(dialog).findByText(/Sin clientes habilitados/),
    ).toBeInTheDocument();

    // Con key propia.
    await userEvent.click(within(dialog).getByRole('button', { name: 'Agregar cliente' }));
    await userEvent.click(within(dialog).getByLabelText(/Cliente/));
    await userEvent.click(await screen.findByRole('option', { name: 'La Estrella', hidden: true }));
    await userEvent.type(within(dialog).getByLabelText(/Key propia/), 'sk-or-v1-secret-5678');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Habilitar' }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'PUT' && c.path === '/api/v1/admin/llm-servers/srv-or/clients/c-1'),
      ).toBe(true),
    );
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({ api_key: 'sk-or-v1-secret-5678' });

    // Sin key: usa la global del servidor.
    await userEvent.click(await within(dialog).findByRole('button', { name: 'Agregar cliente' }));
    await userEvent.click(within(dialog).getByLabelText(/Cliente/));
    await userEvent.click(await screen.findByRole('option', { name: 'Otro cliente', hidden: true }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Habilitar' }));
    await waitFor(() =>
      expect(
        calls.some((c) => c.method === 'PUT' && c.path === '/api/v1/admin/llm-servers/srv-or/clients/c-2'),
      ).toBe(true),
    );
    expect(calls.filter((c) => c.method === 'PUT')[1]!.body).toEqual({ api_key: null });

    // Recargado: solo …last4, nunca la key.
    expect(await within(dialog).findByText('…5678')).toBeInTheDocument();
    expect(within(dialog).getByText('clave global del servidor')).toBeInTheDocument();
    expect(dialog.textContent).not.toContain('sk-or-v1-secret-5678');
  });

  it('filtra la lista entre Conversación y Embeddings con su predeterminado por tipo', async () => {
    mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    expect(await screen.findByText('Qwen 3.5 9B')).toBeInTheDocument();
    expect(screen.getByText('Predeterminado').closest('tr')).toHaveTextContent('Qwen 3.5 9B');
    expect(screen.queryByText('Embeddings Atentina')).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole('radio', { name: 'Embeddings' }));
    expect(await screen.findByText('Embeddings Atentina')).toBeInTheDocument();
    expect(screen.queryByText('Qwen 3.5 9B')).not.toBeInTheDocument();
    expect(screen.getAllByText('Predeterminado')).toHaveLength(1);
    expect(screen.getByText('Predeterminado').closest('tr')).toHaveTextContent('Embeddings Atentina');
    expect(screen.getByText('Al día')).toBeInTheDocument();
  });

  it('crea un modelo de embeddings sin parámetros, razonamiento ni proveedores, con prefijo de la consulta', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('radio', { name: 'Embeddings' }));
    await userEvent.click(await screen.findByRole('button', { name: /Nuevo modelo/ }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText(/Tipo/)).toBeEnabled();
    const prefix = within(dialog).getByLabelText(/Prefijo de la consulta/);
    expect(prefix.tagName).toBe('TEXTAREA');
    expect(within(dialog).queryByLabelText(/Razonamiento/)).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/Parámetros aceptados/)).not.toBeInTheDocument();
    expect(within(dialog).queryByRole('button', { name: /Valores por defecto/ })).not.toBeInTheDocument();
    expect(within(dialog).queryByLabelText(/Proveedores de OpenRouter/)).not.toBeInTheDocument();

    await userEvent.type(within(dialog).getByLabelText(/Slug/), 'qwen-embeddings-qa');
    await userEvent.type(within(dialog).getByLabelText(/Nombre/), 'Qwen Embeddings QA');
    await userEvent.type(within(dialog).getByLabelText(/Modelo en el servidor/), 'qwen/qwen3-embedding-8b');
    await userEvent.type(prefix, 'Instruct: buscar{enter}Query: ');
    expect(prefix).toHaveValue('Instruct: buscar\nQuery: ');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Crear modelo' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-models')).toBe(true),
    );
    const created = calls.find((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-models')!;
    expect(created.body).toMatchObject({
      slug: 'qwen-embeddings-qa',
      label: 'Qwen Embeddings QA',
      task: 'embedding',
      server_id: 'srv-own',
      model: 'qwen/qwen3-embedding-8b',
      query_prefix: 'Instruct: buscar\nQuery: ',
      provider: null,
      reasoning: 'none',
      params: [],
      defaults: {},
      thinking_defaults: {},
      is_default: false,
      enabled: true,
    });
    expect(calls.some((c) => c.path.endsWith('/reindex-preview'))).toBe(false);
  });

  it('muestra y conserva los saltos de línea del prefijo de la consulta al editar', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('radio', { name: 'Embeddings' }));
    const row = (await screen.findByText('Embeddings Atentina')).closest('tr')!;
    await userEvent.click(within(row).getByRole('button', { name: 'Editar' }));
    const dialog = await screen.findByRole('dialog');
    const prefix = within(dialog).getByLabelText(/Prefijo de la consulta/);
    expect(prefix.tagName).toBe('TEXTAREA');
    expect(prefix).toHaveValue(EMB.query_prefix);
    await userEvent.type(prefix, 'Z');
    expect(prefix).toHaveValue(`${EMB.query_prefix}Z`);
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'PATCH' && c.path === '/api/v1/admin/llm-models/m-emb')).toBe(true),
    );
    expect(calls.find((c) => c.method === 'PATCH')!.body).toMatchObject({
      query_prefix: `${EMB.query_prefix}Z`,
      is_default: true,
    });
  });

  it('la prueba de un modelo de embeddings muestra dimensiones y tiempo', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('radio', { name: 'Embeddings' }));
    let row = (await screen.findByText('Embeddings QA')).closest('tr')!;
    expect(within(row).getByText('Sin probar')).toBeInTheDocument();
    await userEvent.click(within(row).getByRole('button', { name: 'Probar' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'POST' && c.path === '/api/v1/admin/llm-models/m-emb2/test')).toBe(
        true,
      ),
    );
    row = (await screen.findByText('Embeddings QA')).closest('tr')!;
    expect(await within(row).findByText('4096 dimensiones · 180 ms')).toBeInTheDocument();
  });

  it('pide reindex-preview y confirma con filas, tokens y costo antes de marcar otro default de embeddings', async () => {
    const calls = mockApi();
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('radio', { name: 'Embeddings' }));
    const row = (await screen.findByText('Embeddings QA')).closest('tr')!;
    await userEvent.click(within(row).getByRole('button', { name: 'Editar' }));
    const dialog = await screen.findByRole('dialog');
    expect(within(dialog).getByLabelText(/Tipo/)).toBeDisabled();
    await userEvent.click(within(dialog).getByRole('switch', { name: /Predeterminado/ }));
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await screen.findByText(
        /Se recalculan 3\.400 entradas y 12 huecos de todos los clientes \(~120\.000 tokens, ~US\$ 0,12\)\. Mientras tanto, la búsqueda por significado solo ve lo recalculado; la búsqueda por palabras ve todo\./,
      ),
    ).toBeInTheDocument();
    const preview = calls.find((c) => c.path === '/api/v1/admin/llm-models/m-emb2/reindex-preview')!;
    expect(preview.method).toBe('GET');
    expect(preview.query).toContain('model=qwen%2Fqwen3-embedding-4b');
    expect(calls.some((c) => c.method === 'PATCH')).toBe(false);
    await userEvent.click(screen.getByRole('button', { name: 'Confirmar' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'PATCH' && c.path === '/api/v1/admin/llm-models/m-emb2')).toBe(true),
    );
    expect(calls.find((c) => c.method === 'PATCH')!.body).toMatchObject({ is_default: true });
  });

  it('cambiar el modelo del default de embeddings pide preview y confirma sin US$ si no hay precio', async () => {
    const calls = mockApi({ preview: { entries: 10, gaps: 2, tokens: 500, cost_usd: null } });
    renderWithProviders(<AdminLlmPage />, { me: ADMIN });
    await userEvent.click(await screen.findByRole('radio', { name: 'Embeddings' }));
    const row = (await screen.findByText('Embeddings Atentina')).closest('tr')!;
    await userEvent.click(within(row).getByRole('button', { name: 'Editar' }));
    const dialog = await screen.findByRole('dialog');
    const modelInput = within(dialog).getByLabelText(/Modelo en el servidor/);
    await userEvent.clear(modelInput);
    await userEvent.type(modelInput, 'qwen/qwen3-embedding-4b');
    await userEvent.click(within(dialog).getByRole('button', { name: 'Guardar cambios' }));
    expect(
      await screen.findByText(
        /Se recalculan 10 entradas y 2 huecos de todos los clientes \(~500 tokens\)\. Mientras tanto, la búsqueda por significado solo ve lo recalculado; la búsqueda por palabras ve todo\./,
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/US\$/)).not.toBeInTheDocument();
    const preview = calls.find((c) => c.path === '/api/v1/admin/llm-models/m-emb/reindex-preview')!;
    expect(preview.query).toContain('model=qwen%2Fqwen3-embedding-4b');
    await userEvent.click(screen.getByRole('button', { name: 'Confirmar' }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'PATCH' && c.path === '/api/v1/admin/llm-models/m-emb')).toBe(true),
    );
    expect(calls.find((c) => c.method === 'PATCH')!.body).toMatchObject({
      model: 'qwen/qwen3-embedding-4b',
      is_default: true,
    });
  });

  it('muestra el avance del reindexado y lo refresca cada 5 s hasta quedar Al día', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const reindexing: InferenceModel = { ...EMB, index: { done: 3400, total: 12000 } };
      const done: InferenceModel = { ...EMB, index: { done: 12000, total: 12000 } };
      let modelGets = 0;
      mockApi({
        models: [QWEN, reindexing],
        onModels: () => {
          modelGets += 1;
          return modelGets >= 2 ? [QWEN, done] : [QWEN, reindexing];
        },
      });
      const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
      renderWithProviders(<AdminLlmPage />, { me: ADMIN });
      await user.click(await screen.findByRole('radio', { name: 'Embeddings' }));
      expect(await screen.findByText('Recalculando 3.400 de 12.000')).toBeInTheDocument();
      await act(async () => {
        await vi.advanceTimersByTimeAsync(6000);
      });
      expect(await screen.findByText('Al día')).toBeInTheDocument();
      expect(screen.queryByText(/Recalculando/)).not.toBeInTheDocument();
      expect(modelGets).toBeGreaterThanOrEqual(2);
    } finally {
      vi.useRealTimers();
    }
  });
});
