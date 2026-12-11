import { describe, expect, it } from 'vitest';
import { previewDraft } from './previewMessage';

const PANEL = ['https://atentina.com.ar'];

function preview(draft: Record<string, unknown>) {
  return { source: 'atentina-chat', v: 1, type: 'preview', draft };
}

describe('vista previa', () => {
  it('toma el borrador del panel', () => {
    expect(previewDraft({ origin: PANEL[0], data: preview({ title: 'Nuevo' }) }, PANEL)).toEqual({ title: 'Nuevo' });
  });

  it('ignora un preview de un origen ajeno', () => {
    expect(previewDraft({ origin: 'https://evil.example', data: preview({ title: 'X' }) }, PANEL)).toBeNull();
  });

  it('ignora mensajes que no son preview', () => {
    expect(previewDraft({ origin: PANEL[0], data: { source: 'atentina-chat', v: 1, type: 'open' } }, PANEL)).toBeNull();
    expect(previewDraft({ origin: PANEL[0], data: { source: 'otro', v: 1, type: 'preview', draft: {} } }, PANEL)).toBeNull();
  });
});
