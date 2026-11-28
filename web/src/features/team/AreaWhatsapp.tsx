import { Alert, Anchor, NumberInput, Stack, Switch, Text } from '@mantine/core';
import { Link } from 'react-router';
import type { WaTemplate } from '@/api/types';
import { QueryState } from '@/components/QueryState';
import { ModalAutocomplete, ModalSelect } from '@/components/ModalDropdown';
import { useFeatureLock } from '@/features/billing/features';
import { useWaAccounts, useWaTemplates } from '@/features/whatsapp/api';
import { placeholderNumbers, templateBody } from '@/features/whatsapp/templates';
import { type TemplateVariable, useTemplateVariables } from './templateVariables';
import { type TemplateDraft, WAIT_SECONDS, type WhatsappDraft } from './whatsappDraft';

const key = (name: string, language: string) => `${name}::${language}`;

/** Botones de respuesta rapida del cuerpo de una plantilla de Meta. */
function hasQuickReply(t: WaTemplate): boolean {
  const buttons = (t.components ?? []).find((c) => String(c.type).toUpperCase() === 'BUTTONS');
  const list = Array.isArray(buttons?.buttons) ? (buttons.buttons as { type?: unknown }[]) : [];
  return list.some((b) => String(b.type).toUpperCase() === 'QUICK_REPLY');
}

function hasButtons(t: WaTemplate): boolean {
  return (t.components ?? []).some((c) => String(c.type).toUpperCase() === 'BUTTONS');
}

/** Una plantilla del area: cual es y el valor de cada {{n}} de su cuerpo. */
function TemplateField({
  label,
  description,
  templates,
  value,
  onChange,
  variables,
  expect,
}: {
  label: string;
  description: string;
  /** Las aprobadas de la cuenta. */
  templates: WaTemplate[];
  value: TemplateDraft | null;
  onChange: (next: TemplateDraft | null) => void;
  /** Lo que ofrece cada `{{n}}`, con qué es y cuándo llega. */
  variables: TemplateVariable[];
  /** Si la plantilla tiene que llevar boton de respuesta rapida (rotacion), no llevarlo, o da igual. */
  expect: 'button' | 'no_button';
}) {
  const options = templates.map((t) => ({
    value: key(t.name, t.language),
    label: `${t.name} · ${t.language}`,
  }));
  const current = value ? key(value.name, value.language) : null;
  if (value && current && !options.some((o) => o.value === current))
    options.push({ value: current, label: `${value.name} · ${value.language} (no aprobada)` });
  const picked = templates.find((t) => value && t.name === value.name && t.language === value.language);
  const count = picked
    ? placeholderNumbers(templateBody(picked.components ?? [])).length
    : (value?.params.length ?? 0);

  const pick = (k: string | null) => {
    const t = templates.find((x) => key(x.name, x.language) === k);
    if (!t) return onChange(null);
    const n = placeholderNumbers(templateBody(t.components ?? [])).length;
    onChange({
      name: t.name,
      language: t.language,
      params: Array.from({ length: n }, (_, i) => value?.params[i] ?? ''),
    });
  };
  const setParam = (i: number, text: string) =>
    value && onChange({ ...value, params: value.params.map((p, j) => (j === i ? text : p)) });
  const detail = new Map(variables.map((v) => [v.name, v.detail]));

  return (
    <Stack gap="xs">
      <ModalSelect
        label={label}
        description={description}
        placeholder="Ninguna"
        data={options}
        value={current}
        onChange={pick}
        searchable
        clearable
        nothingFoundMessage="No hay plantillas aprobadas"
      />
      {picked && (
        <Text size="xs" c="dimmed" style={{ whiteSpace: 'pre-line' }} lineClamp={4}>
          {templateBody(picked.components ?? [])}
        </Text>
      )}
      {picked && expect === 'button' && !hasQuickReply(picked) && (
        <Text size="xs" c="yellow.8">
          Esta plantilla no tiene un botón de respuesta rápida: nadie podría aceptar tocándolo. Creá una con
          el botón en Plantillas.
        </Text>
      )}
      {picked && expect === 'no_button' && hasButtons(picked) && (
        <Text size="xs" c="yellow.8">
          Esta plantilla tiene botones y acá tiene que ir sin ellos.
        </Text>
      )}
      {value &&
        Array.from({ length: count }, (_, i) => (
          <ModalAutocomplete
            key={i}
            label={`Valor de {{${i + 1}}}`}
            description={
              i === 0
                ? 'Elegí una de la lista o escribí el nombre de otra variable. Están las de la plataforma, las del pre-call del agente y las que asignan las herramientas de la conversación (sólo si ya corrieron); las del post-call no llegan a la plantilla. Si el dato no llega, va «-».'
                : undefined
            }
            data={variables.map((v) => v.name)}
            renderOption={({ option }) => {
              const text = detail.get(option.value);
              return (
                <>
                  <Text size="sm" className="mono">
                    {option.value}
                  </Text>
                  {text && (
                    <Text size="xs" c="dimmed">
                      {text}
                    </Text>
                  )}
                </>
              );
            }}
            value={value.params[i] ?? ''}
            onChange={(text) => setParam(i, text)}
            classNames={{ input: 'mono' }}
            maxLength={40}
            maw={320}
          />
        ))}
    </Stack>
  );
}

/**
 * WhatsApp de un area (docs/features/EQUIPO_TELEFONIA.md): el numero, las plantillas aprobadas y la espera.
 * En un area de llamada, un switch por momento: al sonar (acompana al timbre), al aceptar (le llega a quien toma la
 * llamada) y la rotacion del WhatsApp de texto; en un area de aviso, la plantilla es el aviso.
 */
export function AreaWhatsapp({
  value,
  onChange,
  delivery,
  clientId,
}: {
  value: WhatsappDraft;
  onChange: (next: WhatsappDraft) => void;
  delivery: 'call' | 'whatsapp';
  /** El cliente del área: de ahí salen sus agentes y herramientas. */
  clientId: string | undefined;
}) {
  const lock = useFeatureLock('whatsapp');
  if (lock.locked)
    return (
      <Alert color="yellow">
        <Text size="sm">
          Tu plan {lock.tierName} no incluye WhatsApp:{' '}
          {delivery === 'whatsapp' ? 'esta área no podrá avisar' : 'el área no podrá avisar por ahí'}.{' '}
          <Anchor component={Link} to="/plan" inherit>
            Ver el plan
          </Anchor>
        </Text>
      </Alert>
    );
  return <WhatsappConnected value={value} onChange={onChange} delivery={delivery} clientId={clientId} />;
}

function WhatsappConnected({
  value,
  onChange,
  delivery,
  clientId,
}: {
  value: WhatsappDraft;
  onChange: (next: WhatsappDraft) => void;
  delivery: 'call' | 'whatsapp';
  clientId: string | undefined;
}) {
  const accounts = useWaAccounts();
  const notice = delivery === 'whatsapp';
  const templates = useWaTemplates(value.accountId || undefined);
  const approved = (templates.data ?? []).filter((t) => t.status === 'APPROVED');
  // Una sola lista para los cuatro momentos: la plantilla es la misma y el valor se resuelve al enviar.
  const variables = useTemplateVariables(clientId);

  return (
    <QueryState query={accounts}>
      {(list) => {
        const usable = list.filter((a) => a.active && a.status === 'connected');
        const options = usable.map((a) => ({
          value: a.id,
          label: a.name ? `${a.display_phone_number} · ${a.name}` : a.display_phone_number,
        }));
        const saved = list.find((a) => a.id === value.accountId);
        if (saved && !usable.includes(saved))
          options.push({ value: saved.id, label: `${saved.display_phone_number} (no conectado)` });
        if (!options.length)
          return (
            <Text size="sm" c="dimmed">
              No hay un número de WhatsApp conectado.{' '}
              <Anchor component={Link} to="/whatsapp" inherit>
                Conectá uno en WhatsApp
              </Anchor>{' '}
              para avisar a las personas del equipo.
            </Text>
          );
        return (
          <Stack gap="sm">
            <ModalSelect
              label="Número que envía"
              description={
                notice
                  ? 'Desde acá sale el aviso. Lo recibe una sola persona: la primera del área con «Recibe WhatsApp».'
                  : 'Desde acá salen los avisos a las personas del equipo con «Recibe WhatsApp».'
              }
              placeholder="Sin WhatsApp"
              data={options}
              value={value.accountId || null}
              onChange={(id) =>
                onChange(
                  id === value.accountId
                    ? value
                    : // Las plantillas son de la cuenta: al cambiarla se eligen de nuevo.
                      {
                        ...value,
                        accountId: id ?? '',
                        template: null,
                        callTemplate: null,
                        acceptTemplate: null,
                      },
                )
              }
              clearable
              maw={420}
            />
            {value.accountId && (
              <QueryState query={templates}>
                {() => (
                  <Stack gap="md">
                    {notice ? (
                      <TemplateField
                        label="Plantilla del aviso"
                        description="Es lo que recibe la persona. Sin botón."
                        templates={approved}
                        value={value.template}
                        onChange={(template) => onChange({ ...value, template })}
                        variables={variables}
                        expect="no_button"
                      />
                    ) : (
                      <>
                        <Stack gap="xs">
                          <Switch
                            label="Al sonar"
                            description="Un WhatsApp a cada persona a la que se llama, junto con el timbre. Sin botón, para que no toquen Aceptar en vez de atender."
                            checked={value.callOn}
                            onChange={(e) =>
                              onChange({
                                ...value,
                                callOn: e.currentTarget.checked,
                                ...(e.currentTarget.checked ? {} : { callTemplate: null }),
                              })
                            }
                          />
                          {value.callOn && (
                            <TemplateField
                              label="Plantilla al sonar"
                              description="Avisa que están llamando. Sin botón."
                              templates={approved}
                              value={value.callTemplate}
                              onChange={(callTemplate) => onChange({ ...value, callTemplate })}
                              variables={variables}
                              expect="no_button"
                            />
                          )}
                        </Stack>
                        <Stack gap="xs">
                          <Switch
                            label="Al aceptar"
                            description="A quien marca 1 y queda conectada, con los datos de «Antes de la conversación». Sin botón."
                            checked={value.acceptOn}
                            onChange={(e) =>
                              onChange({
                                ...value,
                                acceptOn: e.currentTarget.checked,
                                ...(e.currentTarget.checked ? {} : { acceptTemplate: null }),
                              })
                            }
                          />
                          {value.acceptOn && (
                            <TemplateField
                              label="Plantilla al aceptar"
                              description="Le llega a la persona que acepta la derivación."
                              templates={approved}
                              value={value.acceptTemplate}
                              onChange={(acceptTemplate) => onChange({ ...value, acceptTemplate })}
                              variables={variables}
                              expect="no_button"
                            />
                          )}
                        </Stack>
                        <Stack gap="xs">
                          <Switch
                            label="Rotación por WhatsApp de texto"
                            description="Solo cuando el agente de WhatsApp deriva un chat: se manda a una persona por vez y acepta con el botón de respuesta rápida. Sin esto, el agente de WhatsApp no deriva a esta área. En una llamada no se usa."
                            checked={value.rotationOn}
                            onChange={(e) =>
                              onChange({
                                ...value,
                                rotationOn: e.currentTarget.checked,
                                ...(e.currentTarget.checked ? {} : { template: null }),
                              })
                            }
                          />
                          {value.rotationOn && (
                            <>
                              <TemplateField
                                label="Plantilla de rotación"
                                description="Se la manda a una persona por vez; acepta tocando el botón de respuesta rápida."
                                templates={approved}
                                value={value.template}
                                onChange={(template) => onChange({ ...value, template })}
                                variables={variables}
                                expect="button"
                              />
                              <NumberInput
                                label="Espera por persona"
                                description="Segundos que espera a que acepte antes de pasar a la siguiente."
                                min={WAIT_SECONDS.min}
                                max={WAIT_SECONDS.max}
                                suffix=" s"
                                allowDecimal={false}
                                allowNegative={false}
                                value={value.waitSeconds}
                                onChange={(waitSeconds) => onChange({ ...value, waitSeconds })}
                                w={{ base: '100%', xs: 260 }}
                              />
                            </>
                          )}
                        </Stack>
                      </>
                    )}
                  </Stack>
                )}
              </QueryState>
            )}
          </Stack>
        );
      }}
    </QueryState>
  );
}
