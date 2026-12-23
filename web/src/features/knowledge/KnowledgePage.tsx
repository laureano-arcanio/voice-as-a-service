import { Badge, Stack, Tabs } from '@mantine/core';
import { IconBook2, IconHelpCircle } from '@tabler/icons-react';
import { useSearchParams } from 'react-router';
import { PageHeader } from '@/components/PageHeader';
import { PlanGate } from '@/components/PlanGate';
import { useCurrentUser } from '@/features/auth/api';
import { usePlanFeatures } from '@/features/billing/features';
import { useKnowledgeGaps } from './api';
import { EntriesTab } from './EntriesTab';
import { GapsTab } from './GapsTab';

type Tab = 'entradas' | 'pendientes';

/** Conocimiento: bases y entradas de la empresa y preguntas sin respuesta (docs/features/CONOCIMIENTO.md). */
export function KnowledgePage() {
  const me = useCurrentUser();
  const clientId = me.client_id ?? '';
  const [params, setParams] = useSearchParams();
  const tab: Tab = params.get('tab') === 'pendientes' ? 'pendientes' : 'entradas';
  const knowledgeOn = usePlanFeatures().data?.features?.knowledge?.enabled === true;
  const gaps = useKnowledgeGaps(clientId, 'pending', knowledgeOn);
  const pending = gaps.data?.pending ?? 0;

  const goTo = (value: string | null) => {
    if (!value) return;
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value === 'pendientes') next.set('tab', 'pendientes');
        else next.delete('tab');
        return next;
      },
      { replace: true },
    );
  };

  return (
    <Stack gap="md">
      <PageHeader
        title="Conocimiento"
        description="Lo que tus agentes saben de tu empresa: respuestas a preguntas frecuentes, horarios, precios y requisitos."
      />
      <PlanGate
        feature="knowledge"
        what="la base de conocimiento"
        hint="Convertí las preguntas sin respuesta de tus agentes en respuestas para todos."
      >
        <Tabs value={tab} onChange={goTo}>
          <Tabs.List mb="md">
            <Tabs.Tab value="entradas" leftSection={<IconBook2 size={16} />}>
              Entradas
            </Tabs.Tab>
            <Tabs.Tab
              value="pendientes"
              leftSection={<IconHelpCircle size={16} />}
              rightSection={
                pending > 0 ? (
                  <Badge color="yellow" variant="light">
                    {pending}
                  </Badge>
                ) : undefined
              }
            >
              Pendientes
            </Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value="entradas">
            <EntriesTab clientId={clientId} />
          </Tabs.Panel>
          <Tabs.Panel value="pendientes">
            <GapsTab clientId={clientId} enabled={knowledgeOn} />
          </Tabs.Panel>
        </Tabs>
      </PlanGate>
    </Stack>
  );
}
