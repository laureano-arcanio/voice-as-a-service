import {
  IconBook2,
  IconBroadcast,
  IconKey,
  IconLockPassword,
  IconList,
  IconUser,
  IconAddressBook,
  IconApi,
  IconBuilding,
  IconCash,
  IconChartHistogram,
  IconCode,
  IconCpu,
  IconCreditCard,
  IconGavel,
  IconMessageChatbot,
  IconMessageCircle,
  IconMessages,
  IconMicrophone,
  IconPhone,
  IconPhoneCall,
  IconPhoneOutgoing,
  IconRobot,
  IconServer,
  IconSpeakerphone,
  IconStack2,
  IconTool,
  IconUsers,
  IconUsersGroup,
  IconBrandWhatsapp,
  IconHome,
  IconFileText,
  IconVolume,
} from '@tabler/icons-react';
import type { ComponentType } from 'react';
import type { PlanFeatureKey, Role } from '@/api/types';

export interface NavItem {
  to: string;
  label: string;
  icon: ComponentType<{ size?: number; stroke?: number }>;
  /** La función del plan que necesita: sin ella, la navegación la marca con un candado. */
  feature?: PlanFeatureKey | PlanFeatureKey[];
  /** Solo un Admin del cliente (docs/features/EQUIPO_TELEFONIA.md): un Usuario no la ve. */
  adminOnly?: boolean;
}

/** Grupo desplegable del menú: se abre con un click y arranca abierto si contiene la pantalla actual. */
export interface NavGroup {
  label: string;
  icon: ComponentType<{ size?: number; stroke?: number }>;
  items: NavItem[];
}

export type NavEntry = NavItem | NavGroup;

export const isGroup = (e: NavEntry): e is NavGroup => 'items' in e;

// Menú del panel del cliente (también el de un admin que entró como el cliente).
export const CLIENT_NAV: NavEntry[] = [
  { to: '/inicio', label: 'Inicio', icon: IconHome },
  { to: '/reports', label: 'Reportes', icon: IconChartHistogram },
  { to: '/calls', label: 'Conversaciones', icon: IconMessages },
  { to: '/mensajes', label: 'Mensajes', icon: IconMessageCircle },
  { to: '/chat-web', label: 'Chat web', icon: IconMessageChatbot },
  // Sin `feature`: están en todos los planes (docs/features/ESTUDIO.md).
  { to: '/texto-a-voz', label: 'Texto a voz', icon: IconVolume },
  { to: '/transcribir', label: 'Transcribir', icon: IconFileText },
  {
    label: 'Agentes',
    icon: IconRobot,
    items: [
      { to: '/agents', label: 'Mis agentes', icon: IconList },
      // Lo que un agente usa va junto a los agentes (como Vapi y ElevenLabs), no en un grupo aparte.
      { to: '/tools', label: 'Herramientas', icon: IconTool, feature: 'custom_tools' },
      { to: '/knowledge', label: 'Conocimiento', icon: IconBook2, feature: 'knowledge' },
      { to: '/secrets', label: 'Secretos', icon: IconLockPassword, feature: 'custom_tools', adminOnly: true },
      { to: '/models', label: 'Modelos', icon: IconCpu, adminOnly: true },
      { to: '/voices', label: 'Voces', icon: IconMicrophone },
    ],
  },
  {
    label: 'Canales',
    icon: IconBroadcast,
    items: [
      { to: '/whatsapp', label: 'WhatsApp', icon: IconBrandWhatsapp, feature: 'whatsapp', adminOnly: true },
      { to: '/outbound', label: 'Llamadas del agente', icon: IconPhoneOutgoing, feature: 'outbound_calls' },
      { to: '/telefono', label: 'Teléfono del equipo', icon: IconPhoneCall, feature: 'direct_calls' },
      {
        to: '/campaigns',
        label: 'Campañas',
        icon: IconSpeakerphone,
        feature: ['campaigns_voice', 'campaigns_whatsapp'],
      },
    ],
  },
  { to: '/contacts', label: 'Tus clientes', icon: IconAddressBook, feature: 'contacts' },
  { to: '/team', label: 'Tu equipo', icon: IconUsersGroup, feature: 'team' },
  {
    label: 'Developers',
    icon: IconCode,
    items: [
      { to: '/developers', label: 'API keys', icon: IconKey, adminOnly: true },
      { to: '/inference-requests', label: 'Uso de la API', icon: IconApi },
    ],
  },
  {
    label: 'Cuenta',
    icon: IconUser,
    items: [
      { to: '/account', label: 'Números', icon: IconPhone, adminOnly: true },
      { to: '/plan', label: 'Plan', icon: IconCreditCard, adminOnly: true },
    ],
  },
];

// Administración (/admin, docs/ARQUITECTURA.md): la plataforma y las vistas de todos los clientes. El
// resto se ve entrando como el cliente (ficha del cliente o link de una fila).
export const ADMIN_NAV: NavEntry[] = [
  { to: '/admin/reports', label: 'Reportes', icon: IconChartHistogram },
  { to: '/admin/calls', label: 'Conversaciones', icon: IconMessages },
  { to: '/admin/mensajes', label: 'Mensajes', icon: IconMessageCircle },
  { to: '/admin/chat-web', label: 'Chat web', icon: IconMessageChatbot },
  { to: '/admin/agents', label: 'Agentes', icon: IconRobot },
  { to: '/admin/inference-requests', label: 'Uso de la API', icon: IconApi },
  { to: '/admin/llm', label: 'Modelos', icon: IconCpu },
  { to: '/admin/clients', label: 'Clientes', icon: IconBuilding },
  { to: '/admin/numbers', label: 'Números', icon: IconPhone },
  { to: '/admin/tiers', label: 'Tiers', icon: IconStack2 },
  { to: '/admin/billing', label: 'Cobros', icon: IconCash },
  { to: '/admin/users', label: 'Usuarios', icon: IconUsers },
  { to: '/admin/legal', label: 'Legales', icon: IconGavel },
  { to: '/admin/system', label: 'Sistema', icon: IconServer },
];

/** El menú del área: la del cliente o la administración. Un Usuario del cliente no ve lo que es solo de Admin:
 * los ítems `adminOnly` y los grupos que se quedan sin ninguno. */
export function navFor(role: Role, clientAdmin = true): NavEntry[] {
  const entries = role === 'admin' ? ADMIN_NAV : CLIENT_NAV;
  if (clientAdmin) return entries;
  const out: NavEntry[] = [];
  for (const e of entries) {
    if (isGroup(e)) {
      const items = e.items.filter((i) => !i.adminOnly);
      if (items.length) out.push({ ...e, items });
    } else if (!e.adminOnly) {
      out.push(e);
    }
  }
  return out;
}

/** Las pantallas del área, sin grupos. */
export function navItemsFor(role: Role, clientAdmin = true): NavItem[] {
  return navFor(role, clientAdmin).flatMap((e) => (isGroup(e) ? e.items : [e]));
}
