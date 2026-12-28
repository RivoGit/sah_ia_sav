import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowRight,
  Check,
  CheckCheck,
  Download,
  Eraser,
  FileUp,
  History,
  Link2,
  PencilLine,
  RotateCw,
  Scale,
  Send,
  Trash2,
  Undo2,
  X,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { FilterBar, listQuery, Pager, useListParams } from '../components/ListTools'
import { getLang, locale, num, t, tn } from '../i18n'
import { api } from '../lib/api'
import { downloadCsv } from '../lib/csv'
import type { HistoryChange, HistoryEvent, HistoryKind, HistoryPage, Mark } from '../lib/imports'
import { formatDateTime } from '../lib/shops'
import type { Shop } from '../lib/shops'
import { slide } from '../lib/motion'

const PAGE_SIZE = 30
const EXPORT_PAGE = 500
const EXPORT_MAX = 5000

const KINDS: { value: '' | HistoryKind; label: string }[] = [
  { value: '', label: 'Tout' },
  { value: 'status', label: 'Statuts changés' },
  { value: 'review', label: 'Vérifications' },
  { value: 'import', label: 'Dépôts et suppressions' },
]

const ICONS: Record<string, LucideIcon> = {
  'import.applied': Send,
  'import.order_approve': Check,
  'import.orders_approved': CheckCheck,
  'import.order_ignore': X,
  'import.order_reset': Undo2,
  'import.order_assigned': Link2,
  'import.line_corrected': PencilLine,
  'import.created': FileUp,
  'import.retried': RotateCw,
  'import.decided': Scale,
  'import.deleted': Trash2,
  'import.history_cleared': Eraser,
}

function mark(value: Mark | null) {
  if (value === 'NONE' || value === null) return t('aucune marque')
  return value === 'OTHER' ? t('illisible') : value
}

function describe(e: HistoryEvent): string {
  const order = e.order_id ? t('Commande n° {id}', { id: e.order_id }) : t('Page {n}', { n: e.page ?? '?' })
  switch (e.action) {
    case 'import.applied':
      return e.changes.some((c) => c.result === 'changed' || c.result === 'already')
        ? tn(e.changes.length, 'Statut envoyé à la boutique', '{n} statuts envoyés à la boutique')
        : t('Envoi à la boutique non abouti')
    case 'import.order_approve':
      if (e.outcome === 'total') return t('{order} validée : remboursement total', { order })
      if (e.outcome === 'partial') return t('{order} validée : remboursement partiel', { order })
      return t('{order} validée', { order })
    case 'import.orders_approved':
      return tn(e.count ?? 0, '{n} commande validée', '{n} commandes validées ensemble')
    case 'import.order_ignore':
      return t('{order} écartée', { order })
    case 'import.order_reset':
      return t('{order} : choix annulé', { order })
    case 'import.order_assigned':
      return t('{order} confirmée pour la page {page}', { order, page: e.page ?? '?' })
    case 'import.line_corrected':
      return t('Marque corrigée, page {page} : {before} → {after}', {
        page: e.page ?? '?',
        before: mark(e.mark_before),
        after: mark(e.mark_after),
      })
    case 'import.created':
      return tn(e.count ?? 0, 'Bon déposé ({n} page)', 'Bon déposé ({n} pages)')
    case 'import.retried':
      return t('Lecture relancée')
    case 'import.decided':
      return t('Décisions recalculées')
    case 'import.deleted':
      return t('Bon supprimé')
    case 'import.history_cleared':
      return tn(e.count ?? 0, 'Historique effacé ({n} ligne)', 'Historique effacé ({n} lignes)')
    default:
      return e.action
  }
}

const status = (id: number | null, name: string | null) => name ?? (id === null ? '—' : `#${id}`)

function result(c: HistoryChange): string {
  if (c.result === 'changed') return t('Statut changé')
  if (c.result === 'already') return t('Déjà à ce statut')
  if (c.result === 'state_changed') return c.message ?? t('Statut modifié entre-temps : à revoir')
  return c.message ?? t('Refusé par la boutique')
}

/** « Aujourd'hui », « Hier », puis la date complète. */
function dayLabel(value: string) {
  const day = new Date(value)
  const today = new Date()
  const yesterday = new Date()
  yesterday.setDate(today.getDate() - 1)
  if (day.toDateString() === today.toDateString()) return t('Aujourd’hui')
  if (day.toDateString() === yesterday.toDateString()) return t('Hier')
  return day.toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' })
}

const time = (value: string) => new Date(value).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })

function Timeline({
  events,
  showFile,
  onRemove,
}: {
  events: HistoryEvent[]
  showFile: boolean
  onRemove?: (event: HistoryEvent) => void
}) {
  const days: { label: string; events: HistoryEvent[] }[] = []
  for (const e of events) {
    const label = dayLabel(e.created_at)
    if (days.at(-1)?.label !== label) days.push({ label, events: [] })
    days.at(-1)!.events.push(e)
  }
  return (
    <div className="timeline">
      {days.map((day) => (
        <section key={day.label}>
          <h3>{day.label}</h3>
          <ol>
            {day.events.map((e) => {
              const Icon = ICONS[e.action] ?? History
              return (
                <li key={e.id} className={`event ${e.kind}`}>
                  <span className="event-icon">
                    <Icon size={15} strokeWidth={1.7} aria-hidden />
                  </span>
                  <div className="event-body">
                    <strong>{describe(e)}</strong>
                    {e.changes.length > 0 && (
                      <ul className="changes">
                        {e.changes.map((c, i) => {
                          const ok = c.result === 'changed' || c.result === 'already'
                          return (
                            <li key={`${c.order_id}-${i}`}>
                              <span className="mono">
                                n° {c.order_id ?? '—'}
                                {c.reference && ` · ${c.reference}`}
                              </span>
                              <span className="status-move">
                                {status(c.from_status_id, c.from_status_name)} <ArrowRight size={13} />{' '}
                                <b>{status(c.to_status_id, c.to_status_name)}</b>
                              </span>
                              <span className={`badge ${ok ? 'ok' : 'off'}`}>{result(c)}</span>
                            </li>
                          )
                        })}
                      </ul>
                    )}
                    {e.note && <p className="small">« {e.note} »</p>}
                    <p className="muted small event-meta">
                      <time dateTime={e.created_at}>{time(e.created_at)}</time>
                      {e.user_name && <span>{e.user_name}</span>}
                      {showFile && e.filename && (
                        <span>
                          {e.import_exists ? (
                            <Link to={`/imports/${e.import_id}`} className="strong-link">
                              {e.filename}
                            </Link>
                          ) : (
                            t('{name} (supprimé)', { name: e.filename })
                          )}
                        </span>
                      )}
                      {showFile && e.shop_name && <span>{e.shop_name}</span>}
                      {e.notify_customer && <span>{t('e-mail au client demandé')}</span>}
                    </p>
                  </div>
                  {onRemove && e.action !== 'import.history_cleared' && (
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => onRemove(e)}
                      title={t('Effacer cette ligne')}
                      aria-label={t('Effacer cette ligne')}
                    >
                      <Trash2 size={16} strokeWidth={1.6} />
                    </button>
                  )}
                </li>
              )
            })}
          </ol>
        </section>
      ))}
    </div>
  )
}

/** Une ligne par commande pour les statuts, une ligne par geste pour le reste. */
function csvRows(events: HistoryEvent[]) {
  const head = [
    t('Date'), t('Personne'), t('Action'), t('Fichier'), t('Boutique'), t('Commande'), t('Référence'),
    t('Statut avant'), t('Statut après'), t('Résultat'),
  ]
  const rows = events.flatMap((e) => {
    const base = [formatDateTime(e.created_at), e.user_name ?? '', describe(e), e.filename ?? '', e.shop_name ?? '']
    if (e.changes.length === 0) return [[...base, e.order_id ?? '', '', '', '', '']]
    return e.changes.map((c) => [
      ...base,
      c.order_id ?? '',
      c.reference ?? '',
      status(c.from_status_id, c.from_status_name),
      status(c.to_status_id, c.to_status_name),
      result(c),
    ])
  })
  return [head, ...rows]
}

/** Historique de toute l'organisation, avec filtres et export. */
export default function ImportHistory() {
  const { can } = useAuth()
  const queryClient = useQueryClient()
  const list = useListParams()
  const kind = list.get('kind') as '' | HistoryKind
  const query = listQuery(list, { kind, page: list.page, page_size: PAGE_SIZE })
  const history = useQuery({
    queryKey: ['imports', 'history', query, getLang()],
    queryFn: () => api<HistoryPage>(`/imports/history?${query}`),
    placeholderData: keepPreviousData,
  })
  const shops = useQuery({ queryKey: ['shops'], queryFn: () => api<Shop[]>('/shops') })
  const data = history.data

  const erase = useMutation({
    mutationFn: (path: string) => api<{ deleted: number }>(`/imports/history${path}`, { method: 'DELETE' }),
    // Aussi après un refus : l'historique affiché n'était peut-être plus à jour.
    onSettled: () => queryClient.invalidateQueries({ queryKey: ['imports', 'history'] }),
  })
  const reassure = () =>
    `${t('C’est définitif : exportez-les d’abord si vous en avez besoin.')}\n\n${t(
      'Les bons et les commandes de votre boutique ne changent pas. Une ligne gardera la trace de cet effacement.',
    )}`

  function clearAll(count: number) {
    const narrowed = list.filtered || kind !== ''
    const question = narrowed
      ? tn(count, 'Effacer la ligne affichée par ces filtres ?', 'Effacer les {n} lignes affichées par ces filtres ?')
      : tn(count, 'Effacer tout l’historique ({n} ligne) ?', 'Effacer tout l’historique ({n} lignes) ?')
    if (window.confirm(`${question}\n\n${reassure()}`)) erase.mutate(`?${listQuery(list, { kind, expected: count })}`)
  }

  function removeOne(e: HistoryEvent) {
    const line = `${describe(e)}${e.filename ? ` · ${e.filename}` : ''} · ${formatDateTime(e.created_at)}`
    if (window.confirm(`${t('Effacer cette ligne de l’historique ?')}\n\n${line}\n\n${reassure()}`)) {
      erase.mutate(`/${e.id}`)
    }
  }

  const exportCsv = useMutation({
    mutationFn: async () => {
      const events: HistoryEvent[] = []
      for (let page = 1; events.length < EXPORT_MAX; page++) {
        const part = await api<HistoryPage>(
          `/imports/history?${listQuery(list, { kind, page, page_size: EXPORT_PAGE })}`,
        )
        events.push(...part.items)
        if (page * EXPORT_PAGE >= part.total) break
      }
      downloadCsv(`${t('historique-remboursements')}-${new Date().toISOString().slice(0, 10)}.csv`, csvRows(events))
    },
  })

  return (
    <section className="card table-card">
      <div className="tabs" ref={slide} role="tablist" aria-label={t('Type d’action')}>
        {KINDS.map((k) => (
          <button
            key={k.value}
            role="tab"
            aria-selected={kind === k.value}
            className={`tab ${kind === k.value ? 'on' : ''}`}
            onClick={() => list.set({ kind: k.value })}
          >
            {t(k.label)} <span className="count">{num(data?.counts[k.value || 'all'] ?? 0)}</span>
          </button>
        ))}
      </div>
      <FilterBar
        list={list}
        placeholder={t('Fichier, n° de commande, référence…')}
        shops={shops.data ?? []}
        people={data?.people ?? []}
      >
        <span className="history-actions">
          <button
            type="button"
            className="btn ghost small"
            disabled={!data?.total || exportCsv.isPending}
            onClick={() => exportCsv.mutate()}
            title={t('Télécharger les lignes affichées par ces filtres, pour Excel')}
          >
            <Download size={14} /> {exportCsv.isPending ? t('Préparation…') : t('Exporter (CSV)')}
          </button>
          {can('admin') && (
            <button
              type="button"
              className="btn ghost danger small"
              disabled={!data?.clearable || history.isPlaceholderData || erase.isPending}
              onClick={() => data && clearAll(data.clearable)}
            >
              <Trash2 size={14} />{' '}
              {erase.isPending
                ? t('Suppression…')
                : list.filtered || kind
                  ? t('Effacer ces lignes')
                  : t('Effacer l’historique')}
            </button>
          )}
        </span>
      </FilterBar>
      {data && data.total > EXPORT_MAX && (
        <p className="muted small export-note">
          {t('L’export contient les {n} actions les plus récentes : choisissez une période pour les autres.', {
            n: num(EXPORT_MAX),
          })}
        </p>
      )}
      {erase.isError && <p className="alert error">{erase.error.message}</p>}
      {exportCsv.isError && <p className="alert error">{exportCsv.error.message}</p>}

      {history.isPending ? (
        <p className="muted pad">{t('Chargement…')}</p>
      ) : history.isError ? (
        <p className="alert error">{history.error.message}</p>
      ) : history.data.items.length === 0 ? (
        <div className="empty-list">
          <History size={30} strokeWidth={1.2} aria-hidden />
          <strong>
            {list.filtered ? t('Aucune action ne correspond à votre recherche.') : t('Aucune action pour l’instant.')}
          </strong>
          {list.filtered && (
            <button className="btn ghost small" onClick={list.reset}>
              {t('Effacer les filtres')}
            </button>
          )}
        </div>
      ) : (
        <>
          <Timeline events={history.data.items} showFile onRemove={can('admin') ? removeOne : undefined} />
          <Pager
            page={history.data.page}
            pageSize={history.data.page_size}
            total={history.data.total}
            onPage={(page) => list.set({ page: page > 1 ? String(page) : '' })}
          />
        </>
      )}
    </section>
  )
}

/** Historique d'un seul bon, dans sa page. */
export function ImportTrail({ importId }: { importId: string }) {
  const [page, setPage] = useState(1)
  const history = useQuery({
    queryKey: ['imports', 'history', 'one', importId, page, getLang()],
    queryFn: () => api<HistoryPage>(`/imports/history?import_id=${importId}&page=${page}&page_size=${PAGE_SIZE}`),
    placeholderData: keepPreviousData,
  })
  return (
    <section className="card table-card">
      {history.isPending ? (
        <p className="muted pad">{t('Chargement…')}</p>
      ) : history.isError ? (
        <p className="alert error">{history.error.message}</p>
      ) : history.data.items.length === 0 ? (
        <p className="muted pad">{t('Aucune action pour l’instant.')}</p>
      ) : (
        <>
          <Timeline events={history.data.items} showFile={false} />
          <Pager page={history.data.page} pageSize={PAGE_SIZE} total={history.data.total} onPage={setPage} />
        </>
      )}
    </section>
  )
}
