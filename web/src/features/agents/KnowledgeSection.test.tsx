import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useEffect, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { components } from '@/api/schema';
import { CATALOG } from '@/components/variables/fixtures';
import { CLIENT_USER, jsonResponse, renderWithProviders } from '@/test/render';
import { type Draft, fromDraft, toDraft } from './draft';
import { KnowledgeSection } from './KnowledgeSection';

type KnowledgeBase = components['schemas']['KnowledgeBaseOut'];

const base = (slug: string, name: string, description = '', hasMedia = false): KnowledgeBase => ({
  id: `kb-${slug}`,
  slug,
  name,
  description,
  revision: 1,
  used_by: [],
  has_media: hasMedia,
  created_at: '2026-12-22T10:00:00Z',
  updated_at: '2026-12-22T10:00:00Z',
});

const BASES = [base('precios', 'Precios', 'Lista de precios'), base('horarios', 'Horarios', 'Atención')];
const BASES_CON_MEDIA = [
  base('precios', 'Precios', 'Lista de precios', true),
  base('horarios', 'Horarios', 'Atención'),
];

const DEF = {
  id: 'a',
  version: 1,
  agent: { name: 'S', language: 'es-AR' },
  prompt: 'Sos S.',
  first_message: 'Hola',
  analysis: {
    summary: true,
    fields: [{ name: 'nombre', description: 'n', type: 'string' }],
  },
};

const latest = { current: null as unknown as Draft };

function Harness({
  initial,
  errors,
}: {
  initial: Draft;
  errors?: { path: string; message: string }[];
}) {
  const [draft, setDraft] = useState(initial);
  useEffect(() => {
    latest.current = draft;
  }, [draft]);
  return <KnowledgeSection draft={draft} update={(fn) => setDraft(fn)} clientId="c-1" errors={errors} />;
}

function mockApi(bases: KnowledgeBase[]) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string) => {
      const url = new URL(typeof input === 'string' ? input : input.url, 'http://x');
      if (url.pathname === '/api/v1/variables/catalog') return jsonResponse(CATALOG);
      if (url.pathname === '/api/v1/clients/c-1/knowledge-bases') return jsonResponse(bases);
      return jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
}

const optionsOf = (label: RegExp) =>
  within(screen.getByRole('listbox', { name: label, hidden: true }));

async function pickOption(inputName: RegExp, optionName: string) {
  await userEvent.click(screen.getByRole('textbox', { name: inputName }));
  await userEvent.click(
    await optionsOf(inputName).findByRole('option', { name: optionName, hidden: true }),
  );
}

afterEach(() => vi.unstubAllGlobals());

describe('KnowledgeSection', () => {
  it('elige bases, edita los textos sugeridos, cupo y huecos; sacar todas las bases quita el bloque', async () => {
    mockApi(BASES);
    renderWithProviders(<Harness initial={toDraft(DEF)} />, { me: CLIENT_USER });

    const basesInput = await screen.findByRole('textbox', { name: 'Bases de conocimiento' });
    // Sin bases no hay campos ni bloque en la definición.
    expect(screen.queryByRole('textbox', { name: 'Cuándo buscar' })).toBeNull();
    expect(fromDraft(latest.current)).not.toHaveProperty('knowledge');

    await pickOption(/Bases de conocimiento/, 'Precios (precios)');
    await pickOption(/Bases de conocimiento/, 'Horarios (horarios)');
    expect(latest.current.knowledge.bases).toEqual(['precios', 'horarios']);
    expect(fromDraft(latest.current).knowledge).toEqual({
      bases: ['precios', 'horarios'],
      max_results: 3,
      gaps: { enabled: false },
    });

    const when = await screen.findByRole('textbox', { name: 'Cuándo buscar' });
    await waitFor(() => expect(when).toBeEnabled());
    expect(when).toHaveValue(CATALOG.defaults.knowledge_when);
    expect(fromDraft(latest.current).knowledge).not.toHaveProperty('when');
    await userEvent.clear(when);
    expect(fromDraft(latest.current).knowledge).toMatchObject({ when: '' });
    await userEvent.click(screen.getByRole('button', { name: 'Restaurar texto sugerido' }));
    expect(fromDraft(latest.current).knowledge).toMatchObject({
      when: CATALOG.defaults.knowledge_when,
    });

    const max = screen.getByRole('textbox', { name: /Resultados por búsqueda/ });
    await userEvent.clear(max);
    await userEvent.type(max, '5');
    expect(fromDraft(latest.current).knowledge).toMatchObject({ max_results: 5 });

    const gaps = screen.getByRole('switch', { name: /Registrar las preguntas sin respuesta/ });
    expect(gaps).not.toBeChecked();
    expect(screen.queryByRole('textbox', { name: /Base sugerida para los huecos/ })).toBeNull();
    await userEvent.click(gaps);
    expect(fromDraft(latest.current).knowledge).toMatchObject({ gaps: { enabled: true } });
    expect(
      (fromDraft(latest.current).knowledge as { gaps: Record<string, unknown> }).gaps,
    ).not.toHaveProperty('instructions');

    const instructions = await screen.findByRole('textbox', { name: 'Instrucciones de los huecos' });
    await waitFor(() => expect(instructions).toHaveValue(CATALOG.defaults.gaps_instructions));
    await pickOption(/Base sugerida para los huecos/, 'Horarios (horarios)');
    await userEvent.clear(instructions);
    await userEvent.type(instructions, 'Buscá huecos.');
    expect(
      (fromDraft(latest.current).knowledge as { gaps: Record<string, unknown> }).gaps,
    ).toEqual({
      enabled: true,
      base: 'horarios',
      instructions: 'Buscá huecos.',
    });

    await userEvent.click(basesInput);
    await userEvent.click(
      await optionsOf(/Bases de conocimiento/).findByRole('option', {
        name: 'Precios (precios)',
        hidden: true,
      }),
    );
    await userEvent.click(basesInput);
    await userEvent.click(
      await optionsOf(/Bases de conocimiento/).findByRole('option', {
        name: 'Horarios (horarios)',
        hidden: true,
      }),
    );
    expect(latest.current.knowledge.bases).toEqual([]);
    expect(fromDraft(latest.current)).not.toHaveProperty('knowledge');
    expect(screen.queryByRole('textbox', { name: 'Cuándo buscar' })).toBeNull();
  });

  it('sin bases en el cliente explica y lleva a Conocimiento', async () => {
    mockApi([]);
    renderWithProviders(<Harness initial={toDraft(DEF)} />, { me: CLIENT_USER });
    expect(await screen.findByText(/Todavía no hay bases de conocimiento/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Creá una en Conocimiento' })).toHaveAttribute(
      'href',
      '/knowledge',
    );
  });

  it('muestra Cuándo mandar fotos y videos solo si alguna base elegida tiene medios', async () => {
    mockApi(BASES_CON_MEDIA);
    renderWithProviders(<Harness initial={toDraft(DEF)} />, { me: CLIENT_USER });
    await screen.findByRole('textbox', { name: 'Bases de conocimiento' });
    expect(screen.queryByRole('textbox', { name: 'Cuándo mandar fotos y videos' })).toBeNull();

    // Horarios no tiene medios; Precios sí.
    await pickOption(/Bases de conocimiento/, 'Horarios (horarios)');
    expect(screen.queryByRole('textbox', { name: 'Cuándo mandar fotos y videos' })).toBeNull();
    await pickOption(/Bases de conocimiento/, 'Precios (precios)');

    const mediaWhen = await screen.findByRole('textbox', { name: 'Cuándo mandar fotos y videos' });
    await waitFor(() => expect(mediaWhen).toBeEnabled());
    expect(mediaWhen).toHaveValue(CATALOG.defaults.knowledge_media_when);
    expect(fromDraft(latest.current).knowledge).not.toHaveProperty('media_when');

    await userEvent.clear(mediaWhen);
    expect(fromDraft(latest.current).knowledge).toMatchObject({ media_when: '' });
    await userEvent.type(mediaWhen, 'Mandá el video cuando lo pidan.');
    expect(fromDraft(latest.current).knowledge).toMatchObject({
      media_when: 'Mandá el video cuando lo pidan.',
    });
    await userEvent.click(
      screen.getAllByRole('button', { name: 'Restaurar texto sugerido' }).at(-1)!,
    );
    expect(fromDraft(latest.current).knowledge).toMatchObject({
      media_when: CATALOG.defaults.knowledge_media_when,
    });

    // Sacar la base con medios la oculta y no manda media_when.
    await userEvent.click(screen.getByRole('textbox', { name: 'Bases de conocimiento' }));
    await userEvent.click(
      await optionsOf(/Bases de conocimiento/).findByRole('option', {
        name: 'Precios (precios)',
        hidden: true,
      }),
    );
    expect(screen.queryByRole('textbox', { name: 'Cuándo mandar fotos y videos' })).toBeNull();
  });

  it('una base borrada se avisa con el error de su ruta y se puede sacar', async () => {
    mockApi([BASES[0]!]);
    const d = toDraft({
      ...DEF,
      knowledge: {
        bases: ['precios', 'vieja'],
        max_results: 3,
        gaps: { enabled: false },
      },
    });
    renderWithProviders(
      <Harness
        initial={d}
        errors={[{ path: 'knowledge.bases.1', message: "El cliente no tiene la base 'vieja'" }]}
      />,
      { me: CLIENT_USER },
    );
    expect(await screen.findByText('La base vieja ya no existe')).toBeInTheDocument();
    expect(screen.getByText(/El cliente no tiene la base 'vieja'/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Sacar' }));
    expect(latest.current.knowledge.bases).toEqual(['precios']);
    expect(fromDraft(latest.current).knowledge).toMatchObject({ bases: ['precios'] });
    expect(screen.queryByText('La base vieja ya no existe')).toBeNull();
  });

  it('sin análisis, los huecos quedan deshabilitados', async () => {
    mockApi(BASES);
    const d = toDraft({
      ...DEF,
      analysis: undefined,
      knowledge: { bases: ['precios'], max_results: 3, gaps: { enabled: false } },
    });
    renderWithProviders(<Harness initial={d} />, { me: CLIENT_USER });
    const gaps = await screen.findByRole('switch', { name: /Registrar las preguntas sin respuesta/ });
    expect(gaps).toBeDisabled();
    expect(screen.getByText(/El análisis al terminar las detecta/)).toBeInTheDocument();
  });

  it('muestra los errores knowledge.* en su campo', async () => {
    mockApi(BASES_CON_MEDIA);
    const d = toDraft({
      ...DEF,
      knowledge: {
        bases: ['precios'],
        max_results: 3,
        gaps: { enabled: true },
      },
    });
    renderWithProviders(
      <Harness
        initial={d}
        errors={[
          { path: 'knowledge.bases', message: 'Hasta 10 bases' },
          { path: 'knowledge.when', message: 'Muy largo' },
          { path: 'knowledge.media_when', message: 'Mucho texto en medios' },
          { path: 'knowledge.max_results', message: 'Fuera de rango' },
          { path: 'knowledge.gaps.base', message: 'Base inválida' },
          { path: 'knowledge.gaps.instructions', message: 'Mucho texto' },
        ]}
      />,
      { me: CLIENT_USER },
    );
    expect(await screen.findByText('Hasta 10 bases')).toBeInTheDocument();
    expect(screen.getByText('Muy largo')).toBeInTheDocument();
    expect(screen.getByText('Mucho texto en medios')).toBeInTheDocument();
    expect(screen.getByText('Fuera de rango')).toBeInTheDocument();
    expect(screen.getByText('Base inválida')).toBeInTheDocument();
    expect(screen.getByText('Mucho texto')).toBeInTheDocument();
  });
});
