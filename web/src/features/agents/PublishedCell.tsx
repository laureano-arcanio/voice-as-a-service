import { Anchor, Box, Group, Tooltip } from '@mantine/core';
import { IconBrandWhatsapp, IconLink, IconMessageChatbot, IconPhone } from '@tabler/icons-react';
import type { ReactNode } from 'react';
import type { Agent } from '@/api/types';
import { Dash } from '@/components/Badges';

/** Columna "Publicado en" de la lista de agentes: dónde atiende, desde `published`. */
export function PublishedCell({ agent }: { agent: Agent }) {
  const published = agent.published;
  if (!published) return <Dash />;
  const phones = published.phone_numbers ?? [];
  const whatsapps = published.whatsapp_numbers ?? [];
  const callLink = published.call_link_url || '';
  const chat = !!published.web_chat;
  if (!phones.length && !whatsapps.length && !callLink && !chat) return <Dash />;

  const icon = (label: string, children: ReactNode) => (
    <Tooltip label={label} withArrow>
      <Box component="span" role="img" aria-label={label} style={{ display: 'inline-flex' }}>
        {children}
      </Box>
    </Tooltip>
  );

  return (
    <Group gap={8} wrap="nowrap" c="dimmed">
      {phones.length > 0 && icon(`Teléfono: ${phones.join(', ')}`, <IconPhone size={16} />)}
      {whatsapps.length > 0 &&
        icon(`WhatsApp: ${whatsapps.join(', ')}`, <IconBrandWhatsapp size={16} />)}
      {callLink && (
        <Tooltip label="Link para llamar" withArrow>
          <Anchor
            href={callLink}
            target="_blank"
            rel="noopener"
            c="dimmed"
            aria-label="Link para llamar"
            style={{ display: 'inline-flex' }}
          >
            <IconLink size={16} />
          </Anchor>
        </Tooltip>
      )}
      {chat && icon('Chat web', <IconMessageChatbot size={16} />)}
    </Group>
  );
}
