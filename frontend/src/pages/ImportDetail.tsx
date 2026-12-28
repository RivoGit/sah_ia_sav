import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  AlertTriangle,
  ArrowLeft,
  CheckCheck,
  Send,
  ChevronLeft,
  ChevronRight,
  RotateCw,
  Scale,
  Trash2,
  X,
} from 'lucide-react'
import { useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { t, tn } from '../i18n'
import { api } from '../lib/api'
import {
  KIND_LABEL,
  MARK_LABEL,
  MATCH_STATUS,
  fetchPageImage,
  formatSize,
  isRunning,
  strategyLabel,
} from '../lib/imports'
import type { ImportDetail as Detail, ImportItem, PageDetail, PageSummary } from '../lib/imports'
import { formatDateTime } from '../lib/shops'
import { ApplyDialog } from './ApplyDialog'
import { MarkEditor, OrdersPanel, useReview } from './ImportReview'
import type { Review } from './ImportReview'
import { ImportBadge } from './ImportList'
import { ImportTrail } from './ImportHistory'
import { slide } from '../lib/motion'
import { CountUp } from '../components/Motion'

type Filter = 'all' | 'check' | 'found' | 'failed'

// Libellés traduits à l'affichage ({t(f.label)}).
const FILTERS: { value: Filter; label: string; test: (p: PageSummary) => boolean }[] = [
  { value: 'all', label: 'Toutes', test: () => true },
  {
    value: 'check',
    label: 'À vérifier',
    test: (p) =>
      ['probable', 'ambiguous', 'not_found', 'error'].includes(p.match_status) ||
      p.low_confidence ||
      p.marks_other > 0,
  },
  { value: 'found', label: 'Confirmées', test: (p) => ['confirmed', 'continuation'].includes(p.match_status) },
  { value: 'failed', label: 'Non lues', test: (p) => p.status === 'failed' },
]

export default function ImportDetail() {
  const { id = '' } = useParams()
  const { can } = useAuth()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [view, setView] = useState<'orders' | 'pages' | 'history'>('orders')
  const [filter, setFilter] = useState<Filter>('all')
  const [open, setOpen] = useState<number | null>(null)
  const [applyOpen, setApplyOpen] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const detail = useQuery({
    queryKey: ['import', id],
    queryFn: () => api<Detail>(`/imports/${id}`),
    refetchInterval: (q) => (q.state.data && isRunning(q.state.data.status) ? 2000 : false),
  })

  const retry = useMutation({
    mutationFn: () => api<ImportItem>(`/imports/${id}/retry`, { method: 'POST' }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['import', id] })
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
    },
    onError: (e) => setError(e.message),
  })
  const review = useReview(id)
  const decide = useMutation({
    mutationFn: () => api<Detail>(`/imports/${id}/decide`, { method: 'POST' }),
    onSuccess: (data) => {
      queryClient.setQueryData(['import', id], data)
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
    },
    onError: (e) => setError(e.message),
  })
  const remove = useMutation({
    mutationFn: () => api<void>(`/imports/${id}`, { method: 'DELETE' }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
      navigate('/imports')
    },
    onError: (e) => setError(e.message),
  })

  const pages = useMemo(() => {
    const test = FILTERS.find((f) => f.value === filter)!.test
    return detail.data?.pages.filter(test) ?? []
  }, [detail.data, filter])

  if (detail.isPending) return <div className="page muted wait">{t('Chargement…')}</div>
  if (detail.isError)
    return (
      <div className="page">
        <p className="alert error">{detail.error.message}</p>
      </div>
    )
  const d = detail.data
  const running = isRunning(d.status)
  const progress = d.page_count ? Math.round(((d.pages_read + d.pages_failed) / d.page_count) * 100) : 0
  const canRetry =
    !running && (d.pages_failed > 0 || d.pages.some((p) => ['not_found', 'ambiguous', 'error', 'no_shop'].includes(p.match_status)) || d.status === 'failed')

  return (
    <div className="page">
      <header className="page-header">
        <Link to="/imports" className="back-link">
          <ArrowLeft size={16} /> {t('Imports')}
        </Link>
        <div className="row-between">
          <div>
            <h1 className="title-break">{d.filename}</h1>
            <div className="shop-flags">
              <ImportBadge item={d} />
              <span className="muted small">
                {d.shop_name ?? t('Sans boutique')} ·{' '}
                {!running &&
                  `${t('{read}/{total} pages lues ({tokens} k jetons)', {
                    read: d.pages_read,
                    total: d.page_count,
                    tokens: Math.round((d.input_tokens + d.output_tokens) / 1000),
                  })} · `}
                {formatSize(d.file_size)} · {t('déposé le {date}', { date: formatDateTime(d.created_at) })}
                {d.created_by_name && ` ${t('par {name}', { name: d.created_by_name })}`}
              </span>
            </div>
          </div>
          <div className="actions">
            {can('agent') && !running && d.pages_read > 0 && (
              <button
                className="btn ghost"
                disabled={decide.isPending}
                onClick={() => decide.mutate()}
                title={t('Recalculer après un changement des réglages de la boutique')}
              >
                <Scale size={15} /> {d.orders.length ? t('Recalculer les décisions') : t('Calculer les décisions')}
              </button>
            )}
            {can('agent') && !running && d.decisions_approved > 0 && (
              <button className="btn primary" onClick={() => setApplyOpen(true)}>
                <Send size={15} /> {t('Appliquer dans la boutique ({n})', { n: d.decisions_approved })}
              </button>
            )}
            {can('agent') && !running && d.decisions_ready > 0 && (
              <button
                className={`btn ${d.decisions_approved > 0 ? 'ghost' : 'primary'}`}
                disabled={review.approveReady.isPending}
                onClick={() =>
                  window.confirm(
                    tn(
                      d.decisions_ready,
                      'Valider la commande prête ? Rien n’est encore envoyé à la boutique : un essai à blanc sera proposé avant.',
                      'Valider les {n} commandes prêtes ? Rien n’est encore envoyé à la boutique : un essai à blanc sera proposé avant.',
                    ),
                  ) && review.approveReady.mutate(undefined, { onError: (e) => setError(e.message) })
                }
              >
                <CheckCheck size={15} /> {tn(d.decisions_ready, 'Valider la prête', 'Valider les {n} prêtes')}
              </button>
            )}
            {can('agent') && canRetry && (
              <button className="btn ghost" disabled={retry.isPending} onClick={() => retry.mutate()}>
                <RotateCw size={15} /> {t('Relancer')}
              </button>
            )}
            {can('admin') && !running && (
              <button
                className="btn ghost danger"
                disabled={remove.isPending}
                onClick={() => window.confirm(t('Supprimer cet import et ses images ?')) && remove.mutate()}
              >
                <Trash2 size={15} /> {t('Supprimer')}
              </button>
            )}
          </div>
        </div>
      </header>

      <div className="stack-lg wide">
        {running && (
          <div className="card loading-card">
            <div
              className="progress"
              role="progressbar"
              aria-label={t('Chargement…')}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={progress}
            >
              <div style={{ width: `${progress}%` }} />
            </div>
            <p className="muted">{t('Chargement…')}</p>
          </div>
        )}
        {d.error && <div className="alert error">{d.error}</div>}
        {error && <div className="alert error">{error}</div>}

        {/* Pendant la lecture : seulement la barre et « Chargement… », les résultats viennent à la fin. */}
        {!running && (
          <>
            <div className="kpi-grid">
              <Kpi
                label={t('À vérifier')}
                value={d.decisions_to_review}
                tone={d.decisions_to_review ? 'warn' : undefined}
                hint={t('commandes')}
              />
              <Kpi label={t('Prêtes à valider')} value={d.decisions_ready} hint={t('décision sûre')} />
              <Kpi label={t('Validées')} value={d.decisions_approved} hint={t('à appliquer dans la boutique')} />
              <Kpi label={t('Appliquées')} value={d.decisions_applied} tone="ok" hint={t('statut changé dans la boutique')} />
            </div>

            <div className="view-switch" ref={slide} role="tablist">
              <button className={view === 'orders' ? 'on' : ''} onClick={() => setView('orders')} role="tab">
                {t('Décisions par commande')} <span className="count">{d.orders.length}</span>
              </button>
              <button className={view === 'pages' ? 'on' : ''} onClick={() => setView('pages')} role="tab">
                {t('Lecture page par page')} <span className="count">{d.pages.length}</span>
              </button>
              <button className={view === 'history' ? 'on' : ''} onClick={() => setView('history')} role="tab">
                {t('Historique')}
              </button>
            </div>

            {view === 'history' ? (
              <ImportTrail importId={id} />
            ) : view === 'orders' ? (
              <OrdersPanel
                orders={d.orders}
                canEdit={can('agent')}
                review={review}
                onOpenPage={setOpen}
              />
            ) : (
            <section className="card table-card">
              <div className="tabs" ref={slide}>
                {FILTERS.map((f) => (
                  <button
                    key={f.value}
                    className={`tab ${filter === f.value ? 'on' : ''}`}
                    onClick={() => setFilter(f.value)}
                  >
                    {t(f.label)} <span className="count">{d.pages.filter(f.test).length}</span>
                  </button>
                ))}
              </div>
              {pages.length === 0 ? (
                <p className="muted pad">{t('Aucune page ici.')}</p>
              ) : (
                <table className="table clickable">
                  <thead>
                    <tr>
                      <th>{t('Page')}</th>
                      <th>{t('Numéro retenu')}</th>
                      <th>{t('Commande')}</th>
                      <th>{t('Recherche')}</th>
                      <th>{t('Lignes')}</th>
                      <th>{t('Marques')}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {pages.map((p) => (
                      <tr key={p.page_number} onClick={() => setOpen(p.page_number)}>
                        <td>{p.page_number}</td>
                        <td className="mono">{p.best_number ?? '—'}</td>
                        <td>
                          {p.matched_order_id ? (
                            <>
                              <span className="mono">#{p.matched_order_id}</span>
                              <div className="muted small mono">{p.matched_reference}</div>
                            </>
                          ) : (
                            '—'
                          )}
                        </td>
                        <td>
                          {p.status === 'failed' ? (
                            <span className="badge off" title={p.error ?? ''}>
                              {t('Non lue')}
                            </span>
                          ) : p.status === 'pending' ? (
                            <span className="badge soft">{t('En attente')}</span>
                          ) : (
                            <span className={`badge ${MATCH_STATUS[p.match_status].tone}`}>
                              {MATCH_STATUS[p.match_status].label}
                            </span>
                          )}
                        </td>
                        <td>{p.status === 'extracted' ? p.lines : '—'}</td>
                        <td>
                          {p.status === 'extracted' && <MarksSummary page={p} />}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>
            )}
          </>
        )}
      </div>

      {applyOpen && <ApplyDialog importId={id} onClose={() => setApplyOpen(false)} />}

      {!running && open !== null && (
        <PageViewer
          importId={id}
          number={open}
          total={d.page_count}
          onClose={() => setOpen(null)}
          onMove={(n) => setOpen(n)}
          review={can('agent') ? review : null}
        />
      )}
    </div>
  )
}

function Kpi({ label, value, tone, hint }: { label: string; value: string | number; tone?: string; hint?: string }) {
  return (
    <div className={`card kpi ${tone ?? ''}`}>
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">{typeof value === 'number' ? <CountUp value={value} /> : value}</span>
      {hint && <span className="kpi-hint">{hint}</span>}
    </div>
  )
}

function MarksSummary({ page }: { page: PageSummary }) {
  return (
    <span className="marks">
      {page.marks_r > 0 && <span className="mark r">{page.marks_r} R</span>}
      {page.marks_kept > 0 && <span className="mark g">{t('{n} gardé', { n: page.marks_kept })}</span>}
      {page.marks_none > 0 && <span className="mark none">{t('{n} sans', { n: page.marks_none })}</span>}
      {page.marks_other > 0 && <span className="mark other">{t('{n} illisible', { n: page.marks_other })}</span>}
      {page.low_confidence && (
        <span title={t('Marque lue avec peu de certitude')}>
          <AlertTriangle size={14} className="warn-icon" />
        </span>
      )}
    </span>
  )
}

/* ---------- Panneau de lecture d'une page ---------- */
function PageViewer({
  importId,
  number,
  total,
  onClose,
  onMove,
  review,
}: {
  importId: string
  number: number
  total: number
  onClose: () => void
  onMove: (n: number) => void
  review: Review | null
}) {
  const [editError, setEditError] = useState<string | null>(null)
  const page = useQuery({
    queryKey: ['import-page', importId, number],
    queryFn: () => api<PageDetail>(`/imports/${importId}/pages/${number}`),
  })
  const [image, setImage] = useState<string | null>(null)

  useEffect(() => {
    let url: string | null = null
    let cancelled = false
    setImage(null)
    fetchPageImage(importId, number)
      .then((u) => {
        url = u
        if (!cancelled) setImage(u)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
      if (url) URL.revokeObjectURL(url)
    }
  }, [importId, number])

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape') onClose()
      if (e.key === 'ArrowRight' && number < total) onMove(number + 1)
      if (e.key === 'ArrowLeft' && number > 1) onMove(number - 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [number, total, onClose, onMove])

  const p = page.data
  const details = p?.match_details
  return (
    <div className="viewer-backdrop" onClick={onClose}>
      <div className="viewer" onClick={(e) => e.stopPropagation()} role="dialog" aria-label={t('Page {n}', { n: number })}>
        <header className="viewer-head">
          <button className="icon-btn" disabled={number <= 1} onClick={() => onMove(number - 1)} aria-label={t('Page précédente')}>
            <ChevronLeft size={18} />
          </button>
          <strong>
            {t('Page {n} / {total}', { n: number, total })}
          </strong>
          <button className="icon-btn" disabled={number >= total} onClick={() => onMove(number + 1)} aria-label={t('Page suivante')}>
            <ChevronRight size={18} />
          </button>
          <span className="grow" />
          <button className="icon-btn" onClick={onClose} aria-label={t('Fermer')}>
            <X size={18} />
          </button>
        </header>

        <div className="viewer-body">
          <div className="viewer-image">
            {image ? (
              <img src={image} alt={t('Page {n} du bon', { n: number })} />
            ) : (
              <p className="muted pad">{t('Chargement de l’image…')}</p>
            )}
          </div>

          <div className="viewer-data">
            {!p ? (
              <p className="muted wait">{t('Chargement…')}</p>
            ) : p.status === 'failed' ? (
              <div className="alert error">{p.error}</div>
            ) : p.status === 'pending' ? (
              <p className="muted">{t('Page pas encore lue.')}</p>
            ) : (
              <>
                <section>
                  <h3>{t('Commande')}</h3>
                  <div className="match-box">
                    <span className={`badge ${MATCH_STATUS[p.match_status].tone}`}>
                      {MATCH_STATUS[p.match_status].label}
                    </span>
                    {p.matched_order_id && (
                      <span className="mono">
                        #{p.matched_order_id} · {p.matched_reference}
                      </span>
                    )}
                  </div>
                  {details?.message && <p className="small">{details.message}</p>}
                  {details?.value && (
                    <p className="small muted">
                      {t('Trouvée avec')} <b className="mono">{details.value}</b> · {strategyLabel(details.strategy)}
                    </p>
                  )}
                  {details?.evidence && details.evidence.length > 0 && (
                    <ul className="evidence">
                      {details.evidence.map((e) => (
                        <li key={e}>{e}</li>
                      ))}
                    </ul>
                  )}
                  {p.extraction && (
                    <p className="small muted">
                      {[
                        p.extraction.marketplace,
                        p.extraction.order_date,
                        p.extraction.total_amount != null &&
                          `${p.extraction.total_amount.toFixed(2)} ${p.extraction.currency ?? ''}`,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </p>
                  )}
                </section>

                <section>
                  <h3>{t('Lignes lues ({n})', { n: p.line_items.length })}</h3>
                  {editError && <div className="alert error">{editError}</div>}
                  <table className="table compact">
                    <thead>
                      <tr>
                        <th>{t('Article')}</th>
                        <th>{t('Qté')}</th>
                        <th>{t('Marque')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {p.line_items.map((ln) => (
                        <tr key={ln.position}>
                          <td>
                            <div>{ln.article_ref ?? '—'}</div>
                            <div className="muted small">{ln.description}</div>
                            {ln.ean && <div className="muted small mono">EAN {ln.ean}</div>}
                          </td>
                          <td>
                            {ln.quantity_text ?? ln.quantity ?? '—'}
                            {ln.returned_quantity_text && <div className="small">({ln.returned_quantity_text})</div>}
                          </td>
                          <td>
                            <span className={`mark ${ln.mark === 'R' ? 'r' : ln.mark === 'NONE' ? 'none' : ln.mark === 'OTHER' ? 'other' : 'g'}`}>
                              {MARK_LABEL[ln.mark]}
                            </span>
                            {ln.mark !== 'NONE' && ln.mark_confidence != null && (
                              <div className={`small ${ln.mark_confidence < 0.8 ? 'warn-text' : 'muted'}`}>
                                {t('certitude {n} %', { n: Math.round(ln.mark_confidence * 100) })}
                                {ln.mark_text && ` · « ${ln.mark_text} »`}
                              </div>
                            )}
                            {ln.corrected_mark && (
                              <div className="small corrected-note">
                                {t('Corrigé : {mark}', { mark: MARK_LABEL[ln.corrected_mark] })}
                                {ln.corrected_returned && ` (${ln.corrected_returned})`}
                              </div>
                            )}
                            {review && (
                              <MarkEditor
                                line={{
                                  mark: ln.corrected_mark ?? ln.mark,
                                  corrected: ln.corrected_mark != null,
                                  quantity_text: ln.quantity_text,
                                  returned: ln.corrected_returned ?? ln.returned_quantity_text,
                                }}
                                disabled={review.correct.isPending}
                                onChange={(mark, returned) => {
                                  setEditError(null)
                                  review.correct.mutate(
                                    { page: number, position: ln.position, mark, returned },
                                    { onError: (e) => setEditError(e.message) },
                                  )
                                }}
                              />
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                  {p.extraction?.handwritten_notes && p.extraction.handwritten_notes.length > 0 && (
                    <p className="small">
                      {t('Notes manuscrites : {notes}', { notes: p.extraction.handwritten_notes.join(' · ') })}
                    </p>
                  )}
                  {p.extraction?.reading_issues && (
                    <p className="small warn-text">
                      {t('Difficulté de lecture : {issues}', { issues: p.extraction.reading_issues })}
                    </p>
                  )}
                </section>

                <details>
                  <summary>{t('Numéros détectés ({n})', { n: p.candidates?.length ?? 0 })}</summary>
                  <table className="table compact">
                    <thead>
                      <tr>
                        <th>{t('Numéro')}</th>
                        <th>{t('Type retenu')}</th>
                        <th>{t('Libellé imprimé')}</th>
                        <th>{t('Score')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(p.candidates ?? []).map((c) => (
                        <tr key={c.value} title={c.reasons.join(' · ')}>
                          <td className="mono">{c.value}</td>
                          <td>{KIND_LABEL[c.kind] ?? c.kind}</td>
                          <td>{c.labels.join(', ') || '—'}</td>
                          <td>{Math.min(100, Math.round(c.score * 100))}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </details>

                {details?.attempts && details.attempts.length > 0 && (
                  <details>
                    <summary>{t('Recherches dans la boutique ({n})', { n: details.attempts.length })}</summary>
                    <ol className="attempts">
                      {details.attempts.map((a, i) => (
                        <li key={i}>
                          <span className="mono">{a.value}</span> · {strategyLabel(a.strategy)} →{' '}
                          {a.found === 0
                            ? t('aucune commande')
                            : a.found > 1
                              ? t('{n} commandes', { n: a.found })
                              : `#${a.order_id} (${a.outcome === 'confirmed' ? t('recoupée') : a.outcome === 'mismatch' ? t('articles différents') : t('non recoupée')})`}
                        </li>
                      ))}
                    </ol>
                  </details>
                )}
                {p.model && <p className="small muted">{t('Lu par {model}', { model: p.model })}</p>}
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
