import {
  Alert,
  Button,
  Group,
  Modal,
  NumberInput,
  Paper,
  Stack,
  Tabs,
  Text,
  Textarea,
  TextInput,
} from '@mantine/core';
import { useForm } from '@mantine/form';
import { IconInfoCircle } from '@tabler/icons-react';
import { useState } from 'react';
import { useNavigate } from 'react-router';
import type { Campaign, ContactRejected, WaAccount, WaCampaignCreated } from '@/api/types';
import { ModalSelect } from '@/components/ModalDropdown';
import { useAgents } from '@/features/agents/api';
import { CsvFileInput, RejectedTable } from '@/features/contacts/ContactModals';
import { useWaTemplates } from '@/features/whatsapp/api';
import { TEMPLATE_CATEGORY } from '@/features/whatsapp/labels';
import { placeholderNumbers, templateBody } from '@/features/whatsapp/templates';
import { notifyError } from '@/lib/notify';
import { useAddContacts, useAddRecipients, useCreateWhatsAppCampaign } from './api';
import { QrRiskAlert, WhatsappTextFields } from './CampaignFields';
import { QR_CAMPAIGN_TEXT } from './campaignForm';
import { whatsappTextError } from './campaignVariables';
import { csvHelp, waAccountLabel } from './labels';
import { RecipientsPicker } from './RecipientsPicker';
import { EMPTY_RECIPIENTS, type Recipients, recipientsEmpty } from './recipients';

/** Resultado de una carga: cuantos entraron y los salteados con el motivo. */
export function LoadResult({ result }: { result: { added: number; skipped: ContactRejected[] } }) {
  return (
    <Stack gap="xs">
      <Text size="sm">
        Se cargaron <b>{result.added}</b> contactos.
        {result.skipped.length > 0 && ` ${result.skipped.length} quedaron afuera:`}
      </Text>
      {result.skipped.length > 0 && <RejectedTable rows={result.skipped} />}
    </Stack>
  );
}

export function NewCampaignModal({ accounts, onClose }: { accounts: WaAccount[]; onClose: () => void }) {
  const create = useCreateWhatsAppCampaign();
  const navigate = useNavigate();
  const [created, setCreated] = useState<WaCampaignCreated | null>(null);
  const only = accounts.length === 1 ? accounts[0] : undefined;
  const onlyQr = only?.source === 'qr';
  const form = useForm({
    initialValues: {
      name: '',
      account_id: only?.id ?? '',
      template: '',
      text: onlyQr ? QR_CAMPAIGN_TEXT : '',
      text_params: onlyQr ? ['nombre'] : [],
      agent_id: '',
      window_start: 9,
      window_end: 20,
      rate_per_minute: 20,
      csv: '',
    },
    validate: {
      name: (v) => (v.trim() ? null : 'Requerido'),
      account_id: (v) => (v ? null : 'Elegí un número'),
      template: (v, values) =>
        accounts.find((a) => a.id === values.account_id)?.source === 'qr' || v
          ? null
          : 'Elegí una plantilla aprobada',
      text: (v, values) =>
        accounts.find((a) => a.id === values.account_id)?.source === 'qr'
          ? whatsappTextError(v, values.text_params.slice(0, placeholderNumbers(v).length))
          : null,
      window_end: (v, values) => (v > values.window_start ? null : 'Tiene que ser después del inicio'),
    },
  });
  const account = accounts.find((a) => a.id === form.values.account_id);
  const qr = account?.source === 'qr';
  // Las cuentas QR no tienen plantillas de Meta: no se piden (la query quedaría pendiente).
  const templates = useWaTemplates(qr ? undefined : account?.id);
  const agents = useAgents(account?.client_id, false, !!account);
  const approved = (templates.data ?? []).filter((t) => t.status === 'APPROVED');
  const template = approved.find((t) => `${t.name}|${t.language}` === form.values.template);
  const body = template ? templateBody(template.components ?? []) : '';
  const vars = placeholderNumbers(qr ? form.values.text : body).length;

  if (created) {
    return (
      <Modal opened onClose={onClose} title="Campaña creada">
        <Stack>
          <LoadResult result={created} />
          <Text size="sm" c="dimmed">
            Queda en borrador: revisala y usá "Iniciar envío".
          </Text>
          <Group justify="flex-end">
            <Button onClick={() => navigate(`/campaigns/${created.campaign.id}`)}>Ver campaña</Button>
          </Group>
        </Stack>
      </Modal>
    );
  }

  return (
    <Modal opened onClose={onClose} title="Nueva campaña de WhatsApp" size="lg">
      <form
        onSubmit={form.onSubmit((v) => {
          const qrAccount = accounts.find((a) => a.id === v.account_id)?.source === 'qr';
          const common = {
            account_id: v.account_id,
            name: v.name.trim(),
            agent_id: v.agent_id || null,
            window_start: v.window_start,
            window_end: v.window_end,
            rate_per_minute: v.rate_per_minute,
            csv: v.csv.trim() || null,
            recipients: [],
          };
          const done = {
            onSuccess: setCreated,
            onError: (e: unknown) => notifyError(e, 'No se pudo crear la campaña'),
          };
          if (qrAccount) {
            const n = placeholderNumbers(v.text).length;
            create.mutate(
              {
                ...common,
                text: v.text.trim(),
                param_names: Array.from({ length: n }, (_, i) => v.text_params[i].trim()),
              },
              done,
            );
          } else {
            const [name, language] = v.template.split('|');
            create.mutate({ ...common, template_name: name, template_language: language }, done);
          }
        })}
      >
        <Stack>
          <TextInput
            label="Nombre"
            placeholder="Prospectos octubre"
            data-autofocus
            {...form.getInputProps('name')}
          />
          <ModalSelect
            label="Número que envía"
            data={accounts.map((a) => ({ value: a.id, label: waAccountLabel(a) }))}
            allowDeselect={false}
            {...form.getInputProps('account_id')}
            onChange={(v) => {
              const id = v ?? '';
              const next = accounts.find((a) => a.id === id);
              form.setFieldValue('account_id', id);
              form.setFieldValue('template', '');
              form.setFieldValue('agent_id', '');
              form.setFieldValue('text', next?.source === 'qr' ? QR_CAMPAIGN_TEXT : '');
              form.setFieldValue('text_params', next?.source === 'qr' ? ['nombre'] : []);
            }}
          />
          {qr ? (
            <>
              <QrRiskAlert />
              <WhatsappTextFields
                label="Texto del mensaje"
                description="Es lo que recibe el contacto. Texto libre por WhatsApp por QR; cada {{n}} se completa con el dato del contacto que elijas."
                text={form.values.text}
                onText={(text) => {
                  form.setFieldValue('text', text);
                  form.clearFieldError('text');
                }}
                params={form.values.text_params}
                onParams={(text_params) => {
                  form.setFieldValue('text_params', text_params);
                  form.clearFieldError('text');
                }}
                error={typeof form.errors.text === 'string' ? form.errors.text : undefined}
              />
            </>
          ) : (
            <>
              <ModalSelect
                label="Plantilla"
                description="Solo las aprobadas por Meta. Se crean en WhatsApp → Plantillas."
                placeholder={templates.isFetching ? 'Leyendo de Meta…' : 'Elegí una plantilla'}
                disabled={!account}
                data={approved.map((t) => ({
                  value: `${t.name}|${t.language}`,
                  label: `${t.name} · ${t.language} · ${TEMPLATE_CATEGORY[t.category] ?? t.category}`,
                }))}
                nothingFoundMessage="No hay plantillas aprobadas"
                searchable
                {...form.getInputProps('template')}
              />
              {templates.isError && (
                <Alert color="red" icon={<IconInfoCircle size={18} />}>
                  No se pudieron leer las plantillas de Meta.
                </Alert>
              )}
              {body && (
                <Paper p="sm" bg="var(--app-surface-2)">
                  <Text size="sm" style={{ whiteSpace: 'pre-line' }}>
                    {body}
                  </Text>
                </Paper>
              )}
            </>
          )}
          <ModalSelect
            label="Agente que responde"
            description={
              qr
                ? 'Atiende a los contactos que contestan, con tu texto como inicio de la charla.'
                : 'Atiende a los contactos que contestan, con el mensaje de la plantilla como inicio de la charla.'
            }
            placeholder={account ? `El del número (${account.agent_name ?? 'agente'})` : 'El del número'}
            disabled={!account}
            data={(agents.data ?? []).map((a) => ({ value: a.id, label: a.name }))}
            clearable
            searchable
            {...form.getInputProps('agent_id')}
            onChange={(v) => form.setFieldValue('agent_id', v ?? '')}
          />
          <Group grow align="flex-start">
            <NumberInput label="Desde (hora)" min={0} max={23} {...form.getInputProps('window_start')} />
            <NumberInput label="Hasta (hora)" min={1} max={24} {...form.getInputProps('window_end')} />
            <NumberInput
              label="Mensajes por minuto"
              min={1}
              max={600}
              {...form.getInputProps('rate_per_minute')}
            />
          </Group>
          <Textarea
            label="Contactos (CSV)"
            description={csvHelp(qr ? 0 : vars)}
            placeholder={'telefono,nombre\n351 555-1234,Ana'}
            autosize
            minRows={4}
            maxRows={10}
            classNames={{ input: 'mono' }}
            {...form.getInputProps('csv')}
          />
          <CsvFileInput onText={(t) => form.setFieldValue('csv', t)} />
          {!qr && (
            <Text size="xs" c="dimmed">
              Meta cobra cada plantilla entregada a la cuenta de WhatsApp Business del número (la de
              Marketing es la más cara). Conviene escribirles solo a quienes aceptaron recibir mensajes: si
              muchos bloquean o denuncian, Meta baja la calidad del número y su límite de envío. Quien
              responda "No me interesa" o "Baja" no recibe más campañas.
            </Text>
          )}
          <Group justify="flex-end">
            <Button variant="default" onClick={onClose}>
              Cancelar
            </Button>
            <Button type="submit" loading={create.isPending}>
              Crear campaña
            </Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  );
}

/** Suma contactos a una campaña en borrador o pausada. En WhatsApp el CSV sigue siendo posicional
 * ({{1}}, {{2}}...); las campañas de voz (y las de WhatsApp con las variables por nombre) toman los
 * contactos de la agenda. */
export function AddContactsModal({ campaign, onClose }: { campaign: Campaign; onClose: () => void }) {
  const whatsapp = campaign.channel === 'whatsapp';
  const byAgenda = !whatsapp || !campaign.template_params || !!campaign.param_names?.length;
  const addRecipients = useAddRecipients(campaign.id);
  const addContacts = useAddContacts(campaign.id);
  const [csv, setCsv] = useState('');
  const [picked, setPicked] = useState<Recipients>(EMPTY_RECIPIENTS);
  const [result, setResult] = useState<{ added: number; skipped: ContactRejected[] } | null>(null);
  const pending = addRecipients.isPending || addContacts.isPending;
  const fail = (e: unknown) => notifyError(e, 'No se pudieron cargar');

  const sendCsv = () =>
    whatsapp
      ? addRecipients.mutate({ csv, recipients: [] }, { onSuccess: setResult, onError: fail })
      : addContacts.mutate({ csv }, { onSuccess: setResult, onError: fail });
  const sendAgenda = () =>
    addContacts.mutate(
      {
        contact_ids: picked.contactIds,
        csv: picked.csv.trim() || null,
      },
      { onSuccess: setResult, onError: fail },
    );

  const csvForm = (
    <Stack>
      <Textarea
        label="Contactos (CSV)"
        description={
          whatsapp
            ? csvHelp(campaign.template_params ?? 0)
            : 'Con encabezado: telefono (obligatorio), nombre, email y las demás columnas como datos del contacto. Quienes no estén en Tus clientes se agregan.'
        }
        placeholder={'telefono,nombre\n351 555-1234,Ana'}
        autosize
        minRows={6}
        maxRows={14}
        classNames={{ input: 'mono' }}
        value={csv}
        onChange={(e) => setCsv(e.currentTarget.value)}
        data-autofocus
      />
      <CsvFileInput onText={setCsv} />
      <Group justify="flex-end">
        <Button variant="default" onClick={onClose}>
          Cancelar
        </Button>
        <Button disabled={!csv.trim()} loading={pending} onClick={sendCsv}>
          Agregar
        </Button>
      </Group>
    </Stack>
  );

  return (
    <Modal opened onClose={onClose} title="Agregar contactos" size="lg">
      {result ? (
        <Stack>
          <LoadResult result={result} />
          <Group justify="flex-end">
            <Button onClick={onClose}>Listo</Button>
          </Group>
        </Stack>
      ) : byAgenda ? (
        <Tabs defaultValue="agenda">
          <Tabs.List mb="md">
            <Tabs.Tab value="agenda">De tus clientes</Tabs.Tab>
            <Tabs.Tab value="csv">Cargar un CSV</Tabs.Tab>
          </Tabs.List>
          <Tabs.Panel value="agenda">
            <Stack>
              <RecipientsPicker clientId={campaign.client_id} value={picked} onChange={setPicked} />
              <Group justify="flex-end">
                <Button variant="default" onClick={onClose}>
                  Cancelar
                </Button>
                <Button disabled={recipientsEmpty(picked)} loading={pending} onClick={sendAgenda}>
                  Agregar
                </Button>
              </Group>
            </Stack>
          </Tabs.Panel>
          <Tabs.Panel value="csv">{csvForm}</Tabs.Panel>
        </Tabs>
      ) : (
        csvForm
      )}
    </Modal>
  );
}
