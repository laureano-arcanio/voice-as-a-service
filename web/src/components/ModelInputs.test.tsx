import { screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CATALOG } from '@/components/variables/fixtures';
import { jsonResponse, renderWithProviders } from '@/test/render';
import { ModelInputsCard } from './ModelInputs';

afterEach(() => vi.unstubAllGlobals());

function stub() {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const req = input instanceof Request ? input : new Request(input);
      return new URL(req.url).pathname === '/api/v1/variables/catalog'
        ? jsonResponse(CATALOG)
        : jsonResponse({ detail: 'no mock' }, 404);
    }),
  );
}

describe('ModelInputsCard', () => {
  it('en WhatsApp muestra el protocolo del canal y los parámetros plegados', async () => {
    stub();
    renderWithProviders(
      <ModelInputsCard
        system="Hola"
        tools={[{ name: 'x', origin: 'client', description: 'd', parameters: { type: 'object' } }]}
        channel="whatsapp"
      />,
    );
    await userEvent.click(screen.getByRole('button', { name: /Lo que recibe el modelo/ }));
    expect(await screen.findByText('[nota de voz transcripta]')).toBeInTheDocument();
    expect(screen.getByText('Tuya')).toBeInTheDocument();
  });

  it('sin model_tools avisa que la conversación es anterior al registro', async () => {
    stub();
    renderWithProviders(<ModelInputsCard system="Hola" tools={null} channel="voice" />);
    await userEvent.click(screen.getByRole('button', { name: /Lo que recibe el modelo/ }));
    expect(await screen.findByText(/anterior al registro/)).toBeInTheDocument();
    expect(screen.queryByText('[nota de voz transcripta]')).not.toBeInTheDocument();
  });
});
