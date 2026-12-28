import { useQuery } from '@tanstack/react-query'
import { date, getLang, labels, locale, t, texts, tn } from '../i18n'
import { api } from './api'
import { billingQuery, settingsQuery } from './queries'

export type PlanCode = 'trial' | 'starter' | 'pro' | 'business'
export type SubscriptionStatus = 'trialing' | 'active' | 'past_due' | 'canceled'
export type CreditSource = 'trial' | 'plan' | 'pack' | 'manual' | 'refund'

export interface Plan {
  code: PlanCode
  name: string
  price_eur: number | null
  pages_per_month: number | null
  max_shops: number | null
  max_users: number | null
  /** Organisations à créer en plus de la première (null : sans limite, 0 : aucune). */
  max_organisations: number | null
  self_serve: boolean
  description: string
  featured: boolean
}

export interface Bucket {
  id: string
  source: CreditSource
  granted: number
  remaining: number
  expires_at: string | null
  note: string | null
  created_at: string
}

export interface Billing {
  provider: 'stripe' | 'simulated' | null
  subscription_provider: string | null
  plan: Plan
  status: SubscriptionStatus
  current_period_start: string | null
  current_period_end: string | null
  cancel_at_period_end: boolean
  pages_per_month: number | null
  max_shops: number | null
  max_users: number | null
  max_organisations: number | null
  organisations_used: number
  /** Organisation qui porte l'abonnement, quand celle-ci y est rattachée. */
  managed_by: string | null
  shops_used: number
  users_used: number
  balance: number
  /** Organisation de l'administrateur de la plateforme : les pages lues ne sont pas décomptées. */
  unlimited: boolean
  used_this_month: number
  buckets: Bucket[]
  plans: Plan[]
  pack: { pages: number; price_eur: number; validity_days: number }
  trial_pages: number
  low_credit_alert: number
  max_upload_mb: number
  max_pages: number
  portal_available: boolean
  can_manage: boolean
}

/** Ligne « organisations » d'une formule ; rien pour l'essai. */
export const organisationsFact = (plan: Plan) =>
  plan.max_organisations === null
    ? t('Organisations illimitées')
    : plan.max_organisations > 0
      ? tn(plan.max_organisations, '{n} organisation en plus', '{n} organisations en plus')
      : null

/** Une formule telle que l'administrateur de la plateforme la règle (textes non traduits). */
export interface PlanSettings {
  code: PlanCode
  name_fr: string
  name_en: string
  description_fr: string
  description_en: string
  price_eur: number | null
  pages_per_month: number | null
  max_shops: number | null
  max_users: number | null
  self_serve: boolean
  visible: boolean
  featured: boolean
  signup_pages: number
  stripe_price: string
  subscribers: number
}

export interface PackSettings {
  pages: number
  price_eur: number
  validity_days: number
  stripe_price: string
}

export interface GeneralSettings {
  signup_open: boolean
  signups_per_hour: number
  contact_email: string
  low_credit_alert: number
  max_upload_mb: number
  max_pages: number
  extraction_concurrency: number
  openai_model: string
  openai_reasoning_effort: '' | 'none' | 'low' | 'medium' | 'high'
}

export interface AiModel {
  id: string
  input_usd: number
  output_usd: number
  can_skip_reasoning: boolean
  recommended: boolean
  credit_cost_eur: number
  /** 0 : coût estimé, ce modèle a encore lu trop peu de pages. */
  measured_pages: number
  /** Figure encore sur la page de tarifs d'OpenAI. */
  listed: boolean
  /** Dernier changement de prix, et prix d'avant. */
  changed_on: string | null
  previous_input_usd: number | null
  previous_output_usd: number | null
}

export interface AiPrices {
  models: AiModel[]
  checked_on: string
  usd_per_eur: number
  /** La dernière vérification n'a pas abouti. */
  failed: boolean
}

/** Changement de prix d'OpenAI pas encore vu par l'administrateur (`at` nul : rien à annoncer). */
export interface PriceAlert {
  at: string | null
  models: { id: string; in_use: boolean; cost_before: number; cost_after: number }[]
}

/** Montant court dans la langue affichée, avec assez de décimales pour les très petits coûts. */
export function money(value: number, currency: 'EUR' | 'USD', digits = 2) {
  return new Intl.NumberFormat(locale(), {
    style: 'currency',
    currency,
    currencyDisplay: 'narrowSymbol',
    minimumFractionDigits: 2,
    maximumFractionDigits: digits,
  }).format(value)
}

export interface PlatformSettings {
  plans: PlanSettings[]
  pack: PackSettings
  general: GeneralSettings
  ai: AiPrices
  services: { payment: 'stripe' | 'simulated' | null; email: boolean; ai: boolean; dev_trial_pages: number | null }
}

/** Offre publique (page d'accueil, sans connexion). */
export interface Offer {
  plans: Plan[]
  pack: Billing['pack']
  trial_pages: number
  signup_open: boolean
  contact_email: string
}

export interface Movement {
  id: string
  kind: 'grant' | 'debit' | 'refund'
  amount: number
  note: string | null
  import_id: string | null
  import_filename: string | null
  page_number: number | null
  user_name: string | null
  created_at: string
}

export interface CheckoutResult {
  id: string | null
  url: string | null
  message: string
}

export interface CheckoutDetail {
  id: string
  provider: string
  kind: 'plan' | 'pack'
  plan: PlanCode | null
  quantity: number
  amount_eur: number | null
  status: 'open' | 'completed' | 'canceled'
  created_at: string
}

export const STATUS_LABEL = labels<SubscriptionStatus, { label: string; tone: string }>({
  trialing: { label: 'Essai', tone: 'soft' },
  active: { label: 'Active', tone: 'ok' },
  past_due: { label: 'Paiement en retard', tone: 'warn' },
  canceled: { label: 'Résiliée', tone: 'off' },
})

export const SOURCE_LABEL = texts<CreditSource>({
  trial: 'Essai',
  plan: 'Formule',
  pack: 'Recharge',
  manual: 'Offerts',
  refund: 'Rendus',
})

export function limit(value: number | null) {
  return value === null ? t('illimité') : String(value)
}

export function euros(value: number | null) {
  return value === null ? t('Sur devis') : value === 0 ? t('Gratuit') : t('{value} € HT', { value })
}

export function formatDate(value: string | null) {
  return date(value)
}

export function useOffer() {
  return useQuery({ queryKey: ['offer'], queryFn: () => api<Offer>('/billing/offer'), staleTime: 5 * 60_000 })
}

/** Réglages de la plateforme (super-administrateur uniquement). */
export function usePlatformSettings(enabled = true) {
  return useQuery({
    ...settingsQuery,
    enabled,
  })
}

export function planName(plan: PlanSettings) {
  return (getLang() === 'en' && plan.name_en) || plan.name_fr
}

export function useBilling() {
  return useQuery(billingQuery)
}
