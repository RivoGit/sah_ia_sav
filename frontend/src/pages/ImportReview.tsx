import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, ArrowRight, Ban, Check, ChevronDown, Eye, Link2, PencilLine, Undo2 } from 'lucide-react'
import { Fragment, useState } from 'react'
import type { FormEvent } from 'react'
import { t } from '../i18n'
import { api } from '../lib/api'
import { DECISION_STATE, MARK_LABEL, MATCH_STATUS, OUTCOME, VERDICT } from '../lib/imports'
import type { DecisionLine, DecisionState, ImportDetail, Mark, OrderDecision } from '../lib/imports'
import { formatDateTime } from '../lib/shops'
import { slide } from '../lib/motion'

/* ---------- Actions de revue (corrections, rattachement, validation) ---------- */

type ReviewAction = 'approve' | 'ignore' | 'reset'

export function useReview(importId: string) {
  const queryClient = useQueryClient()
  const onSuccess = (data: ImportDetail) => {
    queryClient.setQueryData(['import', importId], data)
    void queryClient.invalidateQueries({ queryKey: ['import-page', importId] })
    void queryClient.invalidateQueries({ queryKey: ['imports'] })
  }
  const post = (path: string, body?: unknown, method = 'POST') =>
    api<ImportDetail>(`/imports/${importId}${path}`, {
      method,
      body: body === undefined ? undefined : JSON.stringify(body),
    })

  return {
    correct: useMutation({
      mutationFn: (v: { page: number; position: number; mark: 'R' | 'G' | null; returned?: string | null }) =>
        post(`/pages/${v.page}/lines/${v.position}`, { mark: v.mark, returned: v.returned ?? null }, 'PATCH'),
      onSuccess,
    }),
    assign: useMutation({
      mutationFn: (v: { page: number; value: string }) => post(`/pages/${v.page}/order`, { value: v.value }),
      onSuccess,
    }),
    review: useMutation({
      mutationFn: (v: { position: number; action: ReviewAction; outcome?: 'total' | 'partial' }) =>
        post(`/orders/${v.position}/review`, { action: v.action, outcome: v.outcome ?? null }),
      onSuccess,
    }),
    approveReady: useMutation({ mutationFn: () => post('/orders/approve-ready'), onSuccess }),
  }
}

export type Review = ReturnType<typeof useReview>

/* ---------- Liste des commandes ---------- */

// Libellés traduits à l'affichage ({t(f.label)}).
const ORDER_FILTERS: { value: 'all' | DecisionState; label: string }[] = [
  { value: 'all', label: 'Toutes' },
  { value: 'to_review', label: 'À vérifier' },
  { value: 'ready', label: 'Prêtes à valider' },
  { value: 'approved', label: 'Validées' },
  { value: 'applied', label: 'Appliquées' },
  { value: 'ignored', label: 'Écartées' },
  { value: 'no_action', label: 'Rien à faire' },
]

export function OrdersPanel({
  orders,
  canEdit,
  review,
  onOpenPage,
}: {
  orders: OrderDecision[]
  canEdit: boolean
  review: Review
  onOpenPage: (page: number) => void
}) {
  const [filter, setFilter] = useState<'all' | DecisionState>('all')
  const [expanded, setExpanded] = useState<number | null>(null)
  const [assigning, setAssigning] = useState(false) // détail ouvert par « Rattacher » : le champ prend le curseur
  const [failure, setFailure] = useState<{ position: number; message: string } | null>(null)
  const shown = orders.filter((o) => filter === 'all' || o.state === filter)
  // Motif partagé par toutes les commandes à vérifier (ex. aucune boutique) : affiché une seule fois.
  const toReview = orders.filter((o) => o.state === 'to_review')
  const common =
    toReview.length > 1 && toReview.every((o) => o.reasons[0] === toReview[0].reasons[0])
      ? toReview[0].reasons[0]
      : null
  const hint = (o: OrderDecision) => o.reasons.find((r) => r !== common)
  const toggle = (position: number | null, assign = false) => {
    setExpanded(position)
    setAssigning(assign)
  }

  return (
    <section className="card table-card">
      <div className="tabs" ref={slide}>
        {ORDER_FILTERS.map((f) => {
          const count = orders.filter((o) => f.value === 'all' || o.state === f.value).length
          if (count === 0 && f.value !== 'all' && f.value !== 'to_review' && f.value !== filter) return null
          return (
            <button key={f.value} className={`tab ${filter === f.value ? 'on' : ''}`} onClick={() => setFilter(f.value)}>
              {t(f.label)} <span className="count">{count}</span>
            </button>
          )
        })}
      </div>
      {common && (
        <div className="alert warn common-reason">
          <AlertTriangle size={16} /> {common}
        </div>
      )}
      {shown.length === 0 ? (
        <p className="muted pad">
          {orders.length === 0
            ? t('Aucune décision calculée pour cet import.')
            : t('Aucune commande ici.')}
        </p>
      ) : (
        <table className="table clickable orders-table">
          <thead>
            <tr>
              <th aria-label={t('Détail')} />
              <th>{t('Page')}</th>
              <th>{t('Commande')}</th>
              <th>{t('Remboursement')}</th>
              <th>{t('État')}</th>
              <th>{t('Statut dans la boutique')}</th>
              <th className="act-head">{t('Actions')}</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((o) => {
              const isOpen = expanded === o.position
              return (
                <Fragment key={o.position}>
                  <tr
                    onClick={(e) => {
                      if ((e.target as HTMLElement).closest('button, a, input')) return
                      toggle(isOpen ? null : o.position)
                    }}
                    className={`order-row ${isOpen ? 'row-open' : ''}`}
                  >
                    <td className="chevron-cell">
                      <button
                        type="button"
                        className="icon-btn"
                        aria-expanded={isOpen}
                        aria-label={t('Détail')}
                        onClick={() => toggle(isOpen ? null : o.position)}
                      >
                        <ChevronDown size={16} className={isOpen ? 'rot' : ''} />
                      </button>
                    </td>
                    <td data-label={t('Page')}>{o.page_numbers.join(', ')}</td>
                    <td data-label={t('Commande')}>
                      {o.matched_order_id ? (
                        <div>
                          <span className="mono">#{o.matched_order_id}</span>
                          <div className="muted small mono">{o.matched_reference}</div>
                        </div>
                      ) : (
                        <span className={`badge ${MATCH_STATUS[o.match_status].tone}`}>
                          {MATCH_STATUS[o.match_status].label}
                        </span>
                      )}
                    </td>
                    <td data-label={t('Remboursement')}>
                      <div>
                        <span className={`badge ${OUTCOME[o.outcome].tone}`}>{OUTCOME[o.outcome].label}</span>
                        <div className="muted small line-counts">
                          {[
                            o.lines_refund > 0 && t('{n} remb.', { n: o.lines_refund }),
                            o.lines_keep > 0 && t('{n} gardé', { n: o.lines_keep }),
                            o.lines_doubt > 0 && t('{n} incertain', { n: o.lines_doubt }),
                          ]
                            .filter(Boolean)
                            .join(' · ')}
                        </div>
                      </div>
                    </td>
                    <td data-label={t('État')}>
                      <div>
                        <span className={`badge ${DECISION_STATE[o.state].tone}`}>{DECISION_STATE[o.state].label}</span>
                        {o.state === 'to_review' && hint(o) && (
                          <div className="muted small reason-hint">{hint(o)}</div>
                        )}
                      </div>
                    </td>
                    <td data-label={t('Statut dans la boutique')} className="small">
                      <StatusMove order={o} />
                    </td>
                    <td className="act-cell">
                      <div className="row-buttons">
                        {o.page_numbers.map((n) => (
                          <button
                            key={n}
                            type="button"
                            className="btn ghost small"
                            onClick={() => onOpenPage(n)}
                            title={t('Voir la page {n}', { n })}
                          >
                            <Eye size={14} />{' '}
                            {o.page_numbers.length > 1 ? t('Page {n}', { n }) : t('Voir la page')}
                          </button>
                        ))}
                        {canEdit && (
                          <OrderActions
                            order={o}
                            review={review}
                            isOpen={isOpen}
                            onDetail={(assign) => toggle(o.position, assign)}
                            onStart={() => setFailure(null)}
                            onError={(message) => setFailure({ position: o.position, message })}
                          />
                        )}
                      </div>
                    </td>
                  </tr>
                  {failure?.position === o.position && (
                    <tr className="row-detail">
                      <td colSpan={7}>
                        <div className="alert error" role="alert">
                          {failure.message}
                        </div>
                      </td>
                    </tr>
                  )}
                  {isOpen && (
                    <tr className="row-detail">
                      <td colSpan={7}>
                        <OrderReview
                          order={o}
                          common={common}
                          canEdit={canEdit}
                          review={review}
                          focusAssign={assigning}
                        />
                      </td>
                    </tr>
                  )}
                </Fragment>
              )
            })}
          </tbody>
        </table>
      )}
    </section>
  )
}

function StatusMove({ order }: { order: OrderDecision }) {
  if (!order.target_status_id) return <span className="muted">—</span>
  return (
    <span className="status-move">
      <span className="muted">{order.current_status_name ?? `#${order.current_status_id ?? '?'}`}</span>
      <ArrowRight size={13} />
      <b>{order.target_status_name ?? `#${order.target_status_id}`}</b>
    </span>
  )
}

/* ---------- Revue d'une commande ---------- */

const NEEDS_ORDER = ['probable', 'ambiguous', 'not_found', 'error', 'pending']

const isReviewed = (o: OrderDecision) => ['approved', 'ignored', 'applied'].includes(o.state)

/** Les gestes de la commande, sur sa ligne : l'étape suivante en premier, sans ouvrir le détail. */
function OrderActions({
  order,
  review,
  isOpen,
  onDetail,
  onStart,
  onError,
}: {
  order: OrderDecision
  review: Review
  isOpen: boolean
  onDetail: (assign: boolean) => void
  onStart: () => void
  onError: (message: string) => void
}) {
  const busy = review.review.isPending || review.correct.isPending || review.assign.isPending
  const options = { onError: (e: Error) => onError(e.message) }
  const act = (action: ReviewAction, outcome?: 'total' | 'partial') => {
    onStart()
    review.review.mutate({ position: order.position, action, outcome }, options)
  }
  if (order.state === 'applied') return null
  if (isReviewed(order)) {
    return (
      <button type="button" className="btn ghost small" disabled={busy} onClick={() => act('reset')}>
        <Undo2 size={14} /> {t('Annuler')}
      </button>
    )
  }

  const canConfirm = order.match_status === 'probable' && order.matched_order_id !== null
  const needsOrder = NEEDS_ORDER.includes(order.match_status)
  const canForce =
    order.outcome === 'undetermined' &&
    order.blockers.length === 0 &&
    order.state === 'to_review' &&
    ['confirmed', 'continuation'].includes(order.match_status)

  return (
    <>
      <button
        type="button"
        className="icon-btn"
        disabled={busy}
        onClick={() => act('ignore')}
        title={t('Écarter')}
        aria-label={t('Écarter')}
      >
        <Ban size={16} strokeWidth={1.6} />
      </button>
      {canConfirm ? (
        <button
          type="button"
          className="btn primary small"
          disabled={busy}
          title={t('La commande n° {id} ({reference}) a été trouvée dans la boutique. Est-ce la bonne ?', {
            id: order.matched_order_id!,
            reference: order.matched_reference ?? '—',
          })}
          onClick={() => {
            onStart()
            review.assign.mutate({ page: order.page_numbers[0], value: order.matched_order_id! }, options)
          }}
        >
          <Check size={14} /> {t('Oui, c’est la bonne')}
        </button>
      ) : needsOrder ? (
        <button type="button" className="btn primary small" disabled={busy} onClick={() => onDetail(true)}>
          <Link2 size={14} /> {t('Rattacher')}
        </button>
      ) : order.state === 'ready' ? (
        <button type="button" className="btn primary small" disabled={busy} onClick={() => act('approve')}>
          <Check size={14} /> {t('Valider : {outcome}', { outcome: OUTCOME[order.outcome].label.toLowerCase() })}
        </button>
      ) : canForce ? (
        <>
          <button type="button" className="btn ghost small" disabled={busy} onClick={() => act('approve', 'total')}>
            {t('Valider en total')}
          </button>
          <button type="button" className="btn ghost small" disabled={busy} onClick={() => act('approve', 'partial')}>
            {t('Valider en partiel')}
          </button>
        </>
      ) : (
        order.state === 'to_review' &&
        !isOpen && (
          <button type="button" className="btn ghost small" onClick={() => onDetail(false)}>
            <PencilLine size={14} /> {t('Vérifier')}
          </button>
        )
      )}
    </>
  )
}

/** Le détail : motifs, bonne commande à rattacher, articles et marques à corriger, trace. */
function OrderReview({
  order,
  common,
  canEdit,
  review,
  focusAssign,
}: {
  order: OrderDecision
  common: string | null
  canEdit: boolean
  review: Review
  focusAssign: boolean
}) {
  const [error, setError] = useState<string | null>(null)
  const reasons = order.reasons.filter((r) => r !== common)
  const head = order.page_numbers[0]
  const busy = review.review.isPending || review.correct.isPending || review.assign.isPending
  const fail = (e: Error) => setError(e.message)
  const applied = order.state === 'applied'
  const reviewed = isReviewed(order)

  return (
    <div className="order-detail">
      {reasons.length > 0 && (
        <ul className="evidence">
          {reasons.map((r) => (
            <li key={r}>{r}</li>
          ))}
        </ul>
      )}
      {error && <div className="alert error">{error}</div>}

      {canEdit && !reviewed && NEEDS_ORDER.includes(order.match_status) && (
        <AssignOrder
          autoFocus={focusAssign}
          pending={review.assign.isPending}
          onAssign={(value) => {
            setError(null)
            review.assign.mutate({ page: head, value }, { onError: fail })
          }}
        />
      )}

      {order.lines.length > 0 && (
        <table className="table compact">
          <thead>
            <tr>
              <th>{t('Page')}</th>
              <th>{t('Article')}</th>
              <th>{t('Qté')}</th>
              <th>{t('Marque lue')}</th>
              <th>{t('Verdict')}</th>
              {canEdit && !reviewed && <th>{t('Correction')}</th>}
            </tr>
          </thead>
          <tbody>
            {order.lines.map((ln) => (
              <tr key={`${ln.page}-${ln.position}`}>
                <td>{ln.page}</td>
                <td>
                  <div>{ln.description || '—'}</div>
                  {ln.ean && <div className="muted small mono">EAN {ln.ean}</div>}
                </td>
                <td>
                  {ln.quantity_text ?? '—'}
                  {ln.returned && <div className="small">({ln.returned})</div>}
                </td>
                <td>
                  {MARK_LABEL[ln.read_mark ?? ln.mark]}
                  {!ln.corrected && ln.mark !== 'NONE' && ln.confidence != null && (
                    <div className={`small ${ln.confidence < 0.8 ? 'warn-text' : 'muted'}`}>
                      {t('certitude {n} %', { n: Math.round(ln.confidence * 100) })}
                    </div>
                  )}
                </td>
                <td>
                  <span className={`mark ${VERDICT[ln.verdict].css}`}>{VERDICT[ln.verdict].label}</span>
                  {ln.note && <div className="muted small">{ln.note}</div>}
                </td>
                {canEdit && !reviewed && (
                  <td>
                    <MarkEditor
                      line={ln}
                      disabled={busy}
                      onChange={(mark, returned) => {
                        setError(null)
                        review.correct.mutate(
                          { page: ln.page, position: ln.position, mark, returned },
                          { onError: fail },
                        )
                      }}
                    />
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {reviewed && (
        <p className="muted small order-trace">
          {applied
            ? (order.apply_message ?? t('Statut changé dans la boutique'))
            : order.state === 'approved'
              ? t('Validée')
              : t('Écartée')}
          {applied
            ? order.applied_by_name && ` · ${t('par {name}', { name: order.applied_by_name })}`
            : order.reviewed_by_name && ` ${t('par {name}', { name: order.reviewed_by_name })}`}
          {(applied ? order.applied_at : order.reviewed_at) &&
            ` ${t('le {date}', { date: formatDateTime((applied ? order.applied_at : order.reviewed_at)!) })}`}
        </p>
      )}
    </div>
  )
}

function AssignOrder({
  pending,
  autoFocus,
  onAssign,
}: {
  pending: boolean
  autoFocus: boolean
  onAssign: (value: string) => void
}) {
  const [value, setValue] = useState('')
  function submit(e: FormEvent) {
    e.preventDefault()
    if (value.trim()) onAssign(value.trim())
  }
  return (
    <form className="assign-order" onSubmit={submit}>
      <label className="small" htmlFor="assign-value">
        {t('Rattacher la bonne commande')}
      </label>
      <input
        id="assign-value"
        autoFocus={autoFocus}
        className="input"
        placeholder={t('ID, référence ou n° marketplace')}
        value={value}
        onChange={(e) => setValue(e.target.value)}
        maxLength={64}
      />
      <button className="btn ghost small" disabled={pending || !value.trim()}>
        <Link2 size={14} /> {t('Rattacher')}
      </button>
    </form>
  )
}

/** Boutons R / G pour corriger une marque ; fraction « 1/2 » pour les quantités multiples. */
export function MarkEditor({
  line,
  disabled,
  onChange,
}: {
  line: Pick<DecisionLine, 'mark' | 'corrected' | 'quantity_text' | 'returned'>
  disabled: boolean
  onChange: (mark: 'R' | 'G' | null, returned?: string | null) => void
}) {
  const several = /\*/.test(line.quantity_text ?? '') || Number((line.quantity_text ?? '').replace(/\D/g, '')) > 1
  const [fraction, setFraction] = useState(line.returned ?? '')
  const current: Mark | null = line.corrected ? line.mark : null
  return (
    <div className="mark-editor">
      {(['R', 'G'] as const).map((m) => (
        <button
          key={m}
          type="button"
          className={`mark-btn ${m === 'R' ? 'r' : 'g'} ${current === m ? 'on' : ''}`}
          disabled={disabled}
          title={m === 'R' ? t('Article retourné : à rembourser') : t('Article gardé')}
          onClick={() => onChange(m, m === 'R' && several && fraction ? fraction : null)}
        >
          {m}
        </button>
      ))}
      {several && (
        <input
          className="input fraction"
          placeholder="1/2"
          value={fraction}
          disabled={disabled}
          onChange={(e) => setFraction(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && fraction && onChange('R', fraction)}
          aria-label={t('Articles retournés sur commandés')}
          title={t('Retournés / commandés, puis Entrée')}
        />
      )}
      {line.corrected && (
        <button
          type="button"
          className="icon-btn"
          disabled={disabled}
          onClick={() => onChange(null)}
          title={t('Revenir à la lecture de l’IA')}
          aria-label={t('Annuler la correction')}
        >
          <Undo2 size={14} />
        </button>
      )}
    </div>
  )
}
