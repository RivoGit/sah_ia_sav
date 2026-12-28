import { dateTime, t, texts } from '../i18n'

export type LookupMode = 'field' | 'id' | 'reference'
export type LookupMatch = 'exact' | 'contains'

export type Platform = 'prestashop' | 'woocommerce' | 'shopify'

export interface OrderState {
  external_id: number
  code: string | null
  name: string
  color: string | null
  paid: boolean
  shipped: boolean
  delivered: boolean
}

export interface Shop {
  id: string
  name: string
  platform: Platform
  base_url: string
  api_key_hint: string
  api_secret_set: boolean
  lookup_mode: LookupMode
  lookup_field: string
  lookup_match: LookupMatch
  status_total_id: number | null
  status_partial_id: number | null
  notify_customer: boolean
  is_active: boolean
  last_checked_at: string | null
  last_check_ok: boolean | null
  last_error: string | null
  states_synced_at: string | null
  created_at: string
}

export interface ShopDetail extends Shop {
  states: OrderState[]
  suggested_total_id: number | null
  suggested_partial_id: number | null
}

export interface ConnectionTest {
  ok: boolean
  message: string
  checks: Record<string, boolean>
}

export interface FoundOrder {
  external_id: string
  reference: string | null
  current_state_id: number | null
  current_state_name: string | null
  total_paid: string | null
  date_add: string | null
  matched_value: string | null
  strategy: string
}

export interface Lookup {
  number: string
  orders: FoundOrder[]
  message: string
  attempts: { strategy: string; found: number; error: string | null }[]
}

export const CHECK_LABELS: Record<string, string> = texts({
  order_states: 'Lire les statuts',
  orders: 'Lire les commandes',
  order_histories: 'Historique des statuts',
  read_orders: 'Lire les commandes (read_orders)',
  write_orders: 'Modifier les commandes (write_orders)',
})

interface PlatformInfo {
  label: string
  urlPlaceholder: string
  keyLabel: string
  keyHelp: string
  secretLabel: string | null
  statusWord: string // « statut » ou « étiquette »
  statusHelp: string
  emailHelp: string | null
  fieldHelp: string
  fieldPlaceholder: string
}

const PLATFORM_FR: Record<Platform, PlatformInfo> = {
  prestashop: {
    label: 'PrestaShop',
    urlPlaceholder: 'https://www.ma-boutique.fr',
    keyLabel: 'Clé webservice',
    keyHelp:
      'PrestaShop › Paramètres avancés › Webservice. Droits : order_states (lecture), orders (lecture), order_histories (lecture et ajout).',
    secretLabel: null,
    statusWord: 'statut',
    statusHelp: 'Les statuts sont lus dans votre boutique : leurs numéros changent d’une boutique à l’autre.',
    emailHelp: 'PrestaShop envoie alors l’e-mail lié au statut choisi.',
    fieldHelp: 'Nom du champ de commande qui contient le numéro marketplace (ex. note).',
    fieldPlaceholder: 'note',
  },
  woocommerce: {
    label: 'WooCommerce',
    urlPlaceholder: 'https://www.ma-boutique.fr',
    keyLabel: 'Clé client (ck_…)',
    keyHelp:
      'WooCommerce › Réglages › Avancé › API REST › Ajouter une clé, droits « Lecture/Écriture ». Copiez la clé client et le secret client.',
    secretLabel: 'Secret client (cs_…)',
    statusWord: 'statut',
    statusHelp:
      'Les statuts sont lus dans votre boutique, y compris ceux ajoutés par une extension (ex. « Remboursement partiel »).',
    emailHelp: null,
    fieldHelp:
      'Champ de commande ou clé « meta » qui contient le numéro marketplace (ex. _zalando_order_id, customer_note).',
    fieldPlaceholder: '_zalando_order_id',
  },
  shopify: {
    label: 'Shopify',
    urlPlaceholder: 'https://ma-boutique.myshopify.com',
    keyLabel: 'Jeton d’accès Admin API (shpat_…)',
    keyHelp:
      'Shopify › Paramètres › Applications › Développer des applications › créer une application avec les accès read_orders et write_orders, puis l’installer.',
    secretLabel: null,
    statusWord: 'étiquette',
    statusHelp:
      'Shopify n’a pas de statut personnalisable : SAH-IA pose une étiquette sur la commande (SAV-Remboursement-total ou SAV-Remboursement-partiel), filtrable dans Shopify.',
    emailHelp: null,
    fieldHelp: 'Attribut de commande qui contient le numéro marketplace, ou « tags » / « note ».',
    fieldPlaceholder: 'note',
  },
}

/** Textes d'aide par plateforme, traduits à la lecture (PLATFORMS[p].keyHelp…). */
export const PLATFORMS = {} as Record<Platform, PlatformInfo>
for (const p of Object.keys(PLATFORM_FR) as Platform[]) {
  Object.defineProperty(PLATFORMS, p, {
    enumerable: true,
    get(): PlatformInfo {
      const fr = PLATFORM_FR[p]
      const tr = (v: string | null) => (v === null ? null : t(v))
      return {
        ...fr,
        keyLabel: t(fr.keyLabel),
        keyHelp: t(fr.keyHelp),
        secretLabel: tr(fr.secretLabel),
        statusWord: t(fr.statusWord),
        statusHelp: t(fr.statusHelp),
        emailHelp: tr(fr.emailHelp),
        fieldHelp: t(fr.fieldHelp),
      }
    },
  })
}

export function formatDateTime(value: string | null) {
  return dateTime(value)
}
