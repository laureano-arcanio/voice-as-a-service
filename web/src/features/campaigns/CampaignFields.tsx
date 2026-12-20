import {
  Alert,
  Checkbox,
  Chip,
  Group,
  NumberInput,
  Paper,
  SegmentedControl,
  SimpleGrid,
  Stack,
  Table,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { IconAlertTriangle, IconInfoCircle } from '@tabler/icons-react';
import { ModalSelect } from '@/components/ModalDropdown';
import type { VariableSpec } from '@/features/agents/definition';
import { placeholderNumbers } from '@/features/whatsapp/templates';
import { type CsvColumn, type MappingAlerts, WA_TEXT_MAX } from './campaignVariables';
import type { FieldApi, VoiceRunValues } from './campaignForm';
import { CONTACT_RESULT, renderTemplate, RETRY_RESULTS, WEEKDAYS } from './labels';

/** Horario permitido, dias, ritmo y fechas de inicio y fin. */
export function ScheduleFields({
  api,
  rateLabel,
  rateHelp,
}: {
  api: FieldApi;
  rateLabel: string;
  rateHelp?: string;
}) {
  return (
    <Stack gap="sm">
      <Group grow align="flex-start">
        <NumberInput label="Desde (hora)" min={0} max={23} {...api.props('window_start')} />
        <NumberInput label="Hasta (hora)" min={1} max={24} {...api.props('window_end')} />
        <NumberInput
          label={rateLabel}
          description={rateHelp}
          min={1}
          max={600}
          {...api.props('rate_per_minute')}
        />
      </Group>
      <Chip.Group
        multiple
        {...(api.props('weekdays') as { value: string[]; onChange: (v: string[]) => void })}
      >
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            Días permitidos
          </Text>
          <Group gap="xs">
            {WEEKDAYS.map((d) => (
              <Chip key={d.value} value={String(d.value)} size="xs">
                {d.label}
              </Chip>
            ))}
          </Group>
          <Text size="xs" c="dimmed">
            Sin ninguno marcado, todos los días. Horas y días son de la hora de Argentina.
          </Text>
        </Stack>
      </Chip.Group>
      <SimpleGrid cols={{ base: 1, sm: 2 }}>
        <TextInput
          type="datetime-local"
          label="Inicio programado"
          description="Vacío: arranca al iniciarla."
          {...api.props('starts_at')}
        />
        <TextInput
          type="datetime-local"
          label="Termina como máximo"
          description="Vacío: sigue hasta terminar la lista."
          {...api.props('ends_at')}
        />
      </SimpleGrid>
    </Stack>
  );
}

/** Secuencial (de a una) o en paralelo con N hasta el tope del plan, y reintentos. */
export function VoiceRunFields({
  api,
  values,
  maxConcurrency,
  onMode,
}: {
  api: FieldApi;
  values: VoiceRunValues;
  maxConcurrency: number | null;
  onMode: (mode: 'sequential' | 'parallel') => void;
}) {
  const noParallel = maxConcurrency != null && maxConcurrency <= 1;
  return (
    <Stack gap="sm">
      <Group align="flex-end" gap="md">
        <Stack gap={4}>
          <Text size="sm" fw={500}>
            Modo
          </Text>
          <SegmentedControl
            aria-label="Modo"
            value={values.mode}
            onChange={(v) => onMode(v as 'sequential' | 'parallel')}
            data={[
              { value: 'sequential', label: 'De a una' },
              { value: 'parallel', label: 'En paralelo', disabled: noParallel },
            ]}
          />
        </Stack>
        {values.mode === 'parallel' && (
          <NumberInput
            label="Llamadas a la vez"
            min={2}
            max={maxConcurrency ?? undefined}
            w={160}
            {...api.props('concurrency')}
          />
        )}
      </Group>
      <Text size="xs" c="dimmed">
        {noParallel
          ? 'Tu plan permite una llamada a la vez por campaña.'
          : maxConcurrency != null
            ? `Tu plan permite hasta ${maxConcurrency} llamadas a la vez por campaña. Cuentan además en el tope de llamadas simultáneas de tu cuenta.`
            : 'Cuentan además en el tope de llamadas simultáneas de tu cuenta.'}
      </Text>
      <Group grow align="flex-start">
        <NumberInput
          label="Intentos por contacto"
          description="Con el primero incluido."
          min={1}
          max={10}
          {...api.props('max_attempts')}
        />
        <NumberInput label="Minutos entre intentos" min={1} max={10080} {...api.props('retry_minutes')} />
      </Group>
      <Checkbox.Group
        label="Se vuelve a llamar si"
        {...(api.props('retry_on') as { value: string[]; onChange: (v: string[]) => void })}
      >
        <Group mt={6} gap="md">
          {RETRY_RESULTS.map((r) => (
            <Checkbox key={r} value={r} label={CONTACT_RESULT[r].label} />
          ))}
        </Group>
      </Checkbox.Group>
    </Stack>
  );
}

/** Webhook opcional: la URL y, si se quiere, el secreto con el que se firman los avisos. */
export function WebhookFields({ api, hasSecret = false }: { api: FieldApi; hasSecret?: boolean }) {
  return (
    <SimpleGrid cols={{ base: 1, sm: 2 }}>
      <TextInput
        label="URL del webhook"
        description="Opcional. Te avisamos por POST cuando termina cada contacto y la campaña."
        placeholder="https://tu-sistema.com/atentina"
        {...api.props('callback_url')}
      />
      <TextInput
        label="Secreto"
        description={
          hasSecret
            ? 'Ya hay uno guardado. Cargá otro solo si querés cambiarlo.'
            : 'Firma los avisos (HMAC-SHA256). Vacío: generamos uno y te lo mostramos una sola vez.'
        }
        {...api.props('callback_secret')}
      />
    </SimpleGrid>
  );
}

/**
 * De qué columna del CSV sale cada variable del agente. Lo que no se mapea usa su default (o llega vacío), y las
 * demás columnas llegan igual con su nombre normalizado. Los avisos no bloquean la creación.
 */
export function VariableMappingFields({
  variables,
  columns,
  mapping,
  onChange,
  alerts,
}: {
  variables: VariableSpec[];
  columns: CsvColumn[];
  mapping: Record<string, number>;
  onChange: (name: string, index: number | null) => void;
  alerts: MappingAlerts;
}) {
  const data = columns.filter((c) => c.data);
  const others = (name: string) =>
    new Set(
      Object.entries(mapping)
        .filter(([n]) => n !== name)
        .map(([, i]) => i),
    );
  return (
    <Stack gap="sm">
      <Text size="sm" fw={600}>
        Variables que espera el agente
      </Text>
      {data.length === 0 ? (
        <Text size="xs" c="dimmed">
          El CSV no trae columnas de datos: se usan los valores por defecto del agente.
        </Text>
      ) : (
        <>
          <Text size="xs" c="dimmed">
            De qué columna del CSV sale cada variable. Lo que no se elige usa su valor por defecto; la columna
            que ya tenía ese nombre se quita del CSV.
          </Text>
          <Table.ScrollContainer minWidth={480}>
            <Table>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Variable</Table.Th>
                  <Table.Th>Columna del CSV</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {variables.map((x) => {
                  const used = others(x.name);
                  return (
                    <Table.Tr key={x.name}>
                      <Table.Td>
                        <Text size="sm" className="mono">
                          {x.name}
                        </Text>
                      </Table.Td>
                      <Table.Td>
                        <ModalSelect
                          size="xs"
                          aria-label={`Columna para ${x.name}`}
                          allowDeselect={false}
                          data={[
                            {
                              value: '',
                              label: x.default.trim()
                                ? `Usar el default: ${x.default}`
                                : 'Vacía (sin dato)',
                            },
                            ...data.map((c) => ({
                              value: String(c.index),
                              label: c.header || c.name,
                              disabled: used.has(c.index),
                            })),
                          ]}
                          value={mapping[x.name] != null ? String(mapping[x.name]) : ''}
                          onChange={(v) => onChange(x.name, v ? Number(v) : null)}
                        />
                      </Table.Td>
                    </Table.Tr>
                  );
                })}
              </Table.Tbody>
            </Table>
          </Table.ScrollContainer>
        </>
      )}
      {alerts.overLimit != null && (
        <Alert color="yellow" icon={<IconInfoCircle size={18} />}>
          El CSV trae {alerts.overLimit} columnas de datos: la API acepta hasta 30 y lo rechaza entero.
        </Alert>
      )}
      {alerts.empty.length > 0 && (
        <Alert color="yellow" icon={<IconInfoCircle size={18} />} title="Variables sin valor">
          {alerts.empty.map((n) => `«${n}»`).join(', ')}{' '}
          {alerts.empty.length === 1 ? 'no tiene' : 'no tienen'} default ni columna: en esas llamadas{' '}
          {alerts.empty.length === 1 ? 'llega vacía' : 'llegan vacías'}.
        </Alert>
      )}
      {alerts.agendaMissing.length > 0 && (
        <Text size="xs" c="dimmed">
          Los contactos de la agenda solo traen nombre, teléfono y email: «
          {alerts.agendaMissing.join('», «')}» llegan vacías (o con su default) en esas llamadas.
        </Text>
      )}
      {alerts.columnsLeft.length > 0 && (
        <Text size="xs" c="dimmed">
          Estas columnas no van a ninguna variable y llegan igual con su nombre normalizado:{' '}
          {alerts.columnsLeft.map((c) => `${c.header} → ${c.name}`).join(', ')}.
        </Text>
      )}
      {alerts.ignored.length > 0 && (
        <Text size="xs" c="dimmed">
          El backend ignora estas columnas:{' '}
          {alerts.ignored.map((c) => `${c.header || '(sin nombre)'} (${c.problem})`).join(', ')}.
        </Text>
      )}
    </Stack>
  );
}

/** Aviso del riesgo de enviar por una cuenta de WhatsApp por QR (no oficial). */
export function QrRiskAlert() {
  return (
    <Alert color="yellow" icon={<IconAlertTriangle size={18} />} title="WhatsApp por QR (no oficial)">
      <Text size="sm">
        Los envíos salen por el canal no oficial de WhatsApp: puede bloquear el número o cerrar la cuenta
        sin apelación. El número comparte un tope de envíos con las respuestas del agente, los avisos y la
        API: las campañas dejan una reserva para que se pueda responder y, si la llenan, esperan sin
        pausarse.
      </Text>
    </Alert>
  );
}

/**
 * Texto de una campaña o seguimiento por una cuenta QR (no oficial): el cuerpo, el dato del contacto
 * de cada {{n}} (los mismos campos que el seguimiento de Meta) y la vista previa con las variables.
 */
export function WhatsappTextFields({
  label,
  description,
  text,
  onText,
  params,
  onParams,
  error,
}: {
  label: string;
  description: string;
  text: string;
  onText: (text: string) => void;
  /** El dato del contacto de cada {{n}}, en orden. */
  params: string[];
  onParams: (params: string[]) => void;
  error?: string;
}) {
  const numbers = placeholderNumbers(text);
  const preview = numbers.map((_, i) => (params[i] ?? '').trim() || `{{${i + 1}}}`);
  return (
    <Stack gap="sm">
      <Textarea
        label={label}
        description={description}
        placeholder="Escribí el texto. Podés usar {{1}}, {{2}}..."
        autosize
        minRows={3}
        maxRows={10}
        maxLength={WA_TEXT_MAX}
        value={text}
        error={error}
        onChange={(e) => onText(e.currentTarget.value)}
      />
      {numbers.map((n, i) => (
        <TextInput
          key={n}
          label={`Dato para {{${n}}}`}
          description="Dato del contacto que completa la variable: nombre, telefono o email."
          placeholder={i === 0 ? 'nombre' : 'telefono'}
          value={params[i] ?? ''}
          onChange={(e) => {
            const next = [...params];
            next[i] = e.currentTarget.value;
            onParams(next);
          }}
        />
      ))}
      {text.trim() && (
        <Paper p="sm" bg="var(--app-surface-2)">
          <Text size="xs" c="dimmed" mb={4}>
            Vista previa
          </Text>
          <Text size="sm" style={{ whiteSpace: 'pre-line' }}>
            {renderTemplate(text, preview)}
          </Text>
        </Paper>
      )}
    </Stack>
  );
}
