import { labels, t, texts } from '../i18n'
import { tokenStore } from './api'

export type ImportStatus = 'queued' | 'processing' | 'done' | 'failed'
export type PageStatus = 'pending' | 'extracted' | 'failed'
export type MatchStatus =
  | 'pending'
  | 'confirmed'
  | 'probable'
  | 'ambiguous'
  | 'not_found'
  | 'continuation'
  | 'no_shop'
  | 'error'
export type Mark = 'R' | 'G' | 'OK' | 'NONE' | 'OTHER'

export interface ImportItem {
  id: string
  filename: string
  file_size: number
  shop_id: string | null
  shop_name: string | null
  status: ImportStatus
  error: string | null
  page_count: number
  pages_read: number
  pages_failed: number
  orders_found: number
  orders_to_check: number
  decisions_ready: number
  decisions_to_review: number
  decisions_approved: number
  decisions_applied: number
  created_at: string
  created_by_name: string | null
  started_at: string | null
  finished_at: string | null
}

export type Situation = 'running' | 'to_review' | 'to_validate' | 'to_apply' | 'done' | 'failed'

export interface Person {
  id: string
  name: string
}

export interface ImportSearch {
  items: ImportItem[]
  total: number
  page: number
  page_size: number
  counts: Record<'all' | Situation, number>
  any_import: boolean
  people: Person[]
}

export interface HistoryChange {
  order_id: string | null
  reference: string | null
  result: 'changed' | 'already' | 'state_changed' | 'failed'
  from_status_id: number | null
  from_status_name: string | null
  to_status_id: number | null
  to_status_name: string | null
  message: string | null
}

export type HistoryKind = 'status' | 'review' | 'import'

export interface HistoryEvent {
  id: string
  created_at: string
  action: string
  kind: HistoryKind
  user_name: string | null
  import_id: string | null
  import_exists: boolean
  filename: string | null
  shop_name: string | null
  order_id: string | null
  page: number | null
  count: number | null
  outcome: Outcome | null
  mark_before: Mark | null
  mark_after: Mark | null
  note: string | null
  notify_customer: boolean
  changes: HistoryChange[]
}

export interface HistoryPage {
  items: HistoryEvent[]
  total: number
  page: number
  page_size: number
  counts: Record<'all' | HistoryKind, number>
  clearable: number
  people: Person[]
}

export interface PageSummary {
  page_number: number
  status: PageStatus
  error: string | null
  match_status: MatchStatus
  matched_order_id: string | null
  matched_reference: string | null
  best_number: string | null
  lines: number
  marks_r: number
  marks_kept: number
  marks_none: number
  marks_other: number
  low_confidence: boolean
}

export type Outcome = 'total' | 'partial' | 'none' | 'undetermined'
export type DecisionState = 'ready' | 'to_review' | 'no_action' | 'approved' | 'ignored' | 'applied'
export type Verdict = 'refund' | 'keep' | 'doubt'

export interface DecisionLine {
  page: number
  position: number
  description: string
  ean: string | null
  size: string | null
  quantity_text: string | null
  mark: Mark
  confidence: number | null
  verdict: Verdict
  returned: string | null
  note: string | null
  corrected: boolean
  read_mark: Mark | null
}

export interface OrderDecision {
  position: number
  page_numbers: number[]
  match_status: MatchStatus
  matched_order_id: string | null
  matched_reference: string | null
  outcome: Outcome
  state: DecisionState
  current_status_id: number | null
  current_status_name: string | null
  target_status_id: number | null
  target_status_name: string | null
  blockers: string[]
  reasons: string[]
  review: 'approved' | 'ignored' | null
  forced_outcome: Outcome | null
  review_note: string | null
  reviewed_by_name: string | null
  reviewed_at: string | null
  apply_result: 'applied' | 'already' | 'state_changed' | 'failed' | null
  apply_message: string | null
  applied_at: string | null
  applied_by_name: string | null
  lines_refund: number
  lines_keep: number
  lines_doubt: number
  lines: DecisionLine[]
}

export interface ImportDetail extends ImportItem {
  pages: PageSummary[]
  orders: OrderDecision[]
  input_tokens: number
  output_tokens: number
}

export interface LineItem {
  position: number
  article_ref: string | null
  description: string
  ean: string | null
  size: string | null
  quantity: number | null
  quantity_text: string | null
  returned_quantity_text: string | null
  mark: Mark
  mark_text: string | null
  mark_confidence: number | null
  corrected_mark: Mark | null
  corrected_returned: string | null
}

export interface Candidate {
  value: string
  kind: string
  score: number
  labels: string[]
  locations: string[]
  reasons: string[]
}

export interface Attempt {
  value: string
  strategy: string
  found: number
  order_id: string | null
  outcome: string
  evidence: string[]
}

export interface PageDetail extends PageSummary {
  extraction: {
    marketplace: string | null
    language: string
    total_amount: number | null
    currency: string | null
    order_date: string | null
    handwritten_notes: string[]
    reading_issues: string | null
  } | null
  candidates: Candidate[] | null
  match_details: {
    value?: string | null
    strategy?: string | null
    evidence?: string[]
    message?: string
    attempts?: Attempt[]
  } | null
  model: string | null
  line_items: LineItem[]
}

export const IMPORT_STATUS = labels<ImportStatus, { label: string; tone: string }>({
  queued: { label: 'En attente', tone: 'soft' },
  processing: { label: 'Lecture en cours', tone: 'info' },
  done: { label: 'Terminé', tone: 'ok' },
  failed: { label: 'Échec', tone: 'off' },
})

export const MATCH_STATUS = labels<MatchStatus, { label: string; tone: string }>({
  pending: { label: 'En attente', tone: 'soft' },
  confirmed: { label: 'Confirmée', tone: 'ok' },
  continuation: { label: 'Suite de page', tone: 'ok' },
  probable: { label: 'Probable', tone: 'warn' },
  ambiguous: { label: 'Plusieurs commandes', tone: 'warn' },
  not_found: { label: 'Introuvable', tone: 'off' },
  no_shop: { label: 'Sans boutique', tone: 'soft' },
  error: { label: 'Boutique injoignable', tone: 'off' },
})

export const OUTCOME = labels<Outcome, { label: string; tone: string }>({
  total: { label: 'Total', tone: 'info' },
  partial: { label: 'Partiel', tone: 'info' },
  none: { label: 'Aucun', tone: 'soft' },
  undetermined: { label: 'À trancher', tone: 'warn' },
})

export const DECISION_STATE = labels<DecisionState, { label: string; tone: string }>({
  ready: { label: 'Prête à valider', tone: 'info' },
  to_review: { label: 'À vérifier', tone: 'warn' },
  no_action: { label: 'Rien à faire', tone: 'soft' },
  approved: { label: 'Validée', tone: 'info' },
  ignored: { label: 'Écartée', tone: 'soft' },
  applied: { label: 'Appliquée', tone: 'ok' },
})

export type ApplyAction = 'would_change' | 'changed' | 'already' | 'state_changed' | 'failed'

export interface ApplyLine {
  position: number
  page_numbers: number[]
  order_id: string | null
  reference: string | null
  action: ApplyAction
  from_status_id: number | null
  from_status_name: string | null
  to_status_id: number | null
  to_status_name: string | null
  message: string
}

export interface ApplyResult {
  dry_run: boolean
  notify_customer: boolean
  results: ApplyLine[]
  detail: ImportDetail
}

export const APPLY_ACTION = labels<ApplyAction, { label: string; tone: string }>({
  would_change: { label: 'Sera changé', tone: 'info' },
  changed: { label: 'Changé', tone: 'ok' },
  already: { label: 'Déjà au bon statut', tone: 'soft' },
  state_changed: { label: 'Statut modifié entre-temps', tone: 'warn' },
  failed: { label: 'Échec', tone: 'off' },
})

export const VERDICT = labels<Verdict, { label: string; css: string }>({
  refund: { label: 'Remboursé', css: 'r' },
  keep: { label: 'Gardé', css: 'g' },
  doubt: { label: 'Incertain', css: 'other' },
})

export const MARK_LABEL = texts<Mark>({
  R: 'R · à rembourser',
  G: 'G · gardé',
  OK: 'OK · gardé',
  NONE: 'Aucune marque',
  OTHER: 'Illisible',
})

export const KIND_LABEL: Record<string, string> = texts({
  marketplace_order_number: 'N° marketplace',
  shop_order_reference: 'Référence boutique',
  shop_order_id: 'ID commande',
  customer_number: 'N° client',
  delivery_number: 'N° livraison',
  invoice_number: 'N° facture',
  other: 'Autre',
})

export function strategyLabel(strategy: string | null | undefined) {
  if (!strategy) return '—'
  if (strategy === 'id') return t('ID de commande')
  if (strategy === 'reference') return t('Référence')
  const [, field, match] = strategy.split(':')
  return match === 'contains' ? t('Champ « {field} » (contient)', { field }) : t('Champ « {field} » (exact)', { field })
}

export function isRunning(status: ImportStatus) {
  return status === 'queued' || status === 'processing'
}

export function formatSize(bytes: number) {
  return bytes > 1024 * 1024
    ? t('{n} Mo', { n: (bytes / 1024 / 1024).toFixed(1) })
    : t('{n} Ko', { n: Math.ceil(bytes / 1024) })
}

/** Image d'une page : chargée avec le jeton, puis affichée via une URL locale. */
export async function fetchPageImage(importId: string, page: number): Promise<string> {
  const response = await fetch(`/api/v1/imports/${importId}/pages/${page}/image`, {
    headers: { Authorization: `Bearer ${tokenStore.get() ?? ''}` },
  })
  if (!response.ok) throw new Error(t('Image indisponible'))
  return URL.createObjectURL(await response.blob())
}

/** Formats de bon acceptés : une seule formulation, reprise partout dans l'application. */
export function bonFormats() {
  return t('PDF, photos ou scans (JPG, PNG, HEIC, TIFF…)')
}
export const BON_EXTENSIONS = ['.pdf', '.jpg', '.jpeg', '.png', '.webp', '.tif', '.tiff', '.bmp', '.gif', '.heic', '.heif']
