import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Check, FileSearch, FileText, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { MouseEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { FilterBar, listQuery, Pager, useListParams } from '../components/ListTools'
import { num, t, tn } from '../i18n'
import { api } from '../lib/api'
import { formatSize, IMPORT_STATUS, isRunning } from '../lib/imports'
import type { ImportItem, ImportSearch, Situation } from '../lib/imports'
import { formatDateTime } from '../lib/shops'
import type { Shop } from '../lib/shops'
import { slide } from '../lib/motion'

const PAGE_SIZE = 20

// Dans l'ordre du travail à faire. Textes traduits à l'affichage.
const SITUATIONS: { value: '' | Situation; label: string; always?: boolean }[] = [
  { value: '', label: 'Tous', always: true },
  { value: 'running', label: 'En lecture' },
  { value: 'to_review', label: 'À vérifier', always: true },
  { value: 'to_validate', label: 'À valider', always: true },
  { value: 'to_apply', label: 'À appliquer', always: true },
  { value: 'done', label: 'Terminés', always: true },
  { value: 'failed', label: 'En échec' },
]

export default function ImportList({ onLoaded }: { onLoaded: (started: boolean) => void }) {
  const { can } = useAuth()
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const list = useListParams()
  const state = list.get('state') as '' | Situation
  const [selected, setSelected] = useState<Map<string, ImportItem>>(new Map())

  const query = listQuery(list, { state, sort: list.get('sort'), page: list.page, page_size: PAGE_SIZE })
  const imports = useQuery({
    queryKey: ['imports', 'search', query],
    queryFn: () => api<ImportSearch>(`/imports/search?${query}`),
    placeholderData: keepPreviousData,
    refetchInterval: (q) => (q.state.data?.items.some((i) => isRunning(i.status)) ? 2000 : false),
  })
  const shops = useQuery({ queryKey: ['shops'], queryFn: () => api<Shop[]>('/shops') })
  const data = imports.data
  const started = data?.any_import

  useEffect(() => {
    if (started !== undefined) onLoaded(started)
  }, [started, onLoaded])

  const remove = useMutation({
    mutationFn: async (items: ImportItem[]) => {
      // Un par un : si l'un échoue, les précédents sont bien supprimés et la liste le montre.
      for (const item of items) await api<void>(`/imports/${item.id}`, { method: 'DELETE' })
    },
    onSettled: () => {
      setSelected(new Map())
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
      void queryClient.invalidateQueries({ queryKey: ['dashboard'] })
    },
  })

  /** Le nom ne suffit pas : un même fichier peut avoir été déposé plusieurs fois. */
  function confirmRemove(items: ImportItem[]) {
    const lines =
      items.length === 1
        ? [
            t('Supprimer « {name} », déposé le {date} ?', {
              name: items[0].filename,
              date: formatDateTime(items[0].created_at),
            }),
            t('Les pages, les images et les décisions de cet import seront effacées définitivement.'),
          ]
        : [
            t('Supprimer ces {n} bons ?', { n: items.length }),
            items
              .slice(0, 8)
              .map((i) => `• ${i.filename} (${formatDateTime(i.created_at)})`)
              .concat(items.length > 8 ? ['…'] : [])
              .join('\n'),
            t('Leurs pages, leurs images et leurs décisions seront effacées définitivement.'),
          ]
    if (items.some((i) => i.decisions_applied > 0)) {
      lines.push(t('Les commandes déjà mises à jour dans votre boutique ne changeront pas.'))
    }
    if (window.confirm(lines.join('\n\n'))) remove.mutate(items)
  }

  function toggle(items: ImportItem[], on: boolean) {
    setSelected((current) => {
      const next = new Map(current)
      for (const item of items) {
        if (on) next.set(item.id, item)
        else next.delete(item.id)
      }
      return next
    })
  }

  function openRow(e: MouseEvent, item: ImportItem) {
    if ((e.target as HTMLElement).closest('a, button, input, label')) return
    if (window.getSelection()?.toString()) return // l'utilisateur copie un texte
    navigate(`/imports/${item.id}`)
  }

  const deletable = data?.items.filter((i) => !isRunning(i.status)) ?? []
  const allSelected = deletable.length > 0 && deletable.every((i) => selected.has(i.id))

  return (
    <>
      {remove.isError && <p className="alert error">{remove.error.message}</p>}
      <section className="card table-card">
        <div className="tabs" ref={slide} role="tablist" aria-label={t('Avancement')}>
          {SITUATIONS.filter((s) => s.always || s.value === state || (s.value && data?.counts[s.value])).map((s) => (
            <button
              key={s.value}
              role="tab"
              aria-selected={state === s.value}
              className={`tab ${state === s.value ? 'on' : ''}`}
              onClick={() => {
                setSelected(new Map())
                list.set({ state: s.value })
              }}
            >
              {t(s.label)} <span className="count">{num(data?.counts[s.value || 'all'] ?? 0)}</span>
            </button>
          ))}
        </div>

        {started !== false && (
          <FilterBar
            list={list}
            placeholder={t('Fichier, n° de commande, référence, n° Zalando…')}
            shops={shops.data ?? []}
            people={data?.people ?? []}
          >
            <select value={list.get('sort')} onChange={(e) => list.set({ sort: e.target.value })} aria-label={t('Trier')}>
              <option value="">{t('Plus récents d’abord')}</option>
              <option value="oldest">{t('Plus anciens d’abord')}</option>
              <option value="name">{t('Nom du fichier (A–Z)')}</option>
            </select>
          </FilterBar>
        )}

        {selected.size > 0 && (
          <div className="bulk-bar">
            <span>{tn(selected.size, '{n} bon sélectionné', '{n} bons sélectionnés')}</span>
            <span className="bulk-actions">
              <button className="btn ghost small" onClick={() => setSelected(new Map())}>
                {t('Annuler')}
              </button>
              <button
                className="btn ghost danger small"
                disabled={remove.isPending}
                onClick={() => confirmRemove([...selected.values()])}
              >
                <Trash2 size={14} /> {remove.isPending ? t('Suppression…') : t('Supprimer')}
              </button>
            </span>
          </div>
        )}

        {imports.isPending ? (
          <p className="muted pad">{t('Chargement…')}</p>
        ) : imports.isError ? (
          <p className="alert error">{imports.error.message}</p>
        ) : imports.data.items.length === 0 ? (
          <EmptyList started={imports.data.any_import} filtered={list.filtered} onReset={list.reset} />
        ) : (
          <>
            <table className={`table clickable imports-table ${imports.isPlaceholderData ? 'refreshing' : ''}`}>
              <thead>
                <tr>
                  {can('admin') && (
                    <th className="check-cell">
                      <input
                        type="checkbox"
                        checked={allSelected}
                        disabled={deletable.length === 0}
                        onChange={(e) => toggle(deletable, e.target.checked)}
                        aria-label={t('Tout sélectionner')}
                      />
                    </th>
                  )}
                  <th>{t('Fichier')}</th>
                  <th>{t('Boutique')}</th>
                  <th>{t('Commandes')}</th>
                  <th>{t('Décisions')}</th>
                  <th>{t('Déposé le')}</th>
                  <th className="next-cell">{t('Prochaine étape')}</th>
                  {can('admin') && <th aria-label={t('Actions')} />}
                </tr>
              </thead>
              <tbody>
                {imports.data.items.map((i) => (
                  <tr key={i.id} className={selected.has(i.id) ? 'selected' : ''} onClick={(e) => openRow(e, i)}>
                    {can('admin') && (
                      <td className="check-cell">
                        <input
                          type="checkbox"
                          checked={selected.has(i.id)}
                          disabled={isRunning(i.status)}
                          onChange={(e) => toggle([i], e.target.checked)}
                          aria-label={t('Sélectionner {name}', { name: i.filename })}
                        />
                      </td>
                    )}
                    <td className="file-cell">
                      <div className="file">
                        <FileText size={18} strokeWidth={1.4} aria-hidden />
                        <div>
                          <Link to={`/imports/${i.id}`} className="strong-link">
                            {i.filename}
                          </Link>
                          <div className="muted small">
                            {tn(i.page_count, '{n} page', '{n} pages')} · {formatSize(i.file_size)}
                            {i.pages_failed > 0 && (
                              <span className="badge off">{t('{n} en échec', { n: i.pages_failed })}</span>
                            )}
                          </div>
                        </div>
                      </div>
                    </td>
                    <td data-label={t('Boutique')}>{i.shop_name ?? '—'}</td>
                    <td data-label={t('Commandes')}>
                      {isRunning(i.status) ? (
                        <span className="muted">—</span>
                      ) : (
                        <span className="badges">
                          <span className={`badge ${i.orders_found ? 'ok' : 'soft'}`}>
                            {tn(i.orders_found, '{n} trouvée', '{n} trouvées')}
                          </span>
                          {i.orders_to_check > 0 && (
                            <span className="badge warn">{t('{n} à vérifier', { n: i.orders_to_check })}</span>
                          )}
                        </span>
                      )}
                    </td>
                    <td data-label={t('Décisions')}>
                      <Decisions item={i} />
                    </td>
                    <td data-label={t('Déposé le')} className="date-cell">
                      <span>
                        {formatDateTime(i.created_at)}
                        <span className="muted small by">{i.created_by_name}</span>
                      </span>
                    </td>
                    <td className="next-cell">
                      <NextStep item={i} canAct={can('agent')} />
                    </td>
                    {can('admin') && (
                      <td className="row-action">
                        <button
                          type="button"
                          className="icon-btn"
                          disabled={isRunning(i.status) || remove.isPending}
                          onClick={() => confirmRemove([i])}
                          title={isRunning(i.status) ? t('Lecture en cours : attendez la fin') : t('Supprimer')}
                          aria-label={t('Supprimer {name}', { name: i.filename })}
                        >
                          <Trash2 size={17} strokeWidth={1.6} />
                        </button>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
            <Pager
              page={imports.data.page}
              pageSize={imports.data.page_size}
              total={imports.data.total}
              onPage={(page) => list.set({ page: page > 1 ? String(page) : '' })}
            />
          </>
        )}
      </section>
    </>
  )
}

export function ImportBadge({ item }: { item: ImportItem }) {
  const s = IMPORT_STATUS[item.status]
  return (
    <span className={`badge ${s.tone}`}>
      {s.label}
      {item.status === 'processing' && ` · ${item.pages_read + item.pages_failed}/${item.page_count}`}
    </span>
  )
}

function Decisions({ item: i }: { item: ImportItem }) {
  if (i.decisions_ready + i.decisions_to_review + i.decisions_approved + i.decisions_applied === 0) {
    return <span className="muted">—</span>
  }
  return (
    <span className="badges">
      {i.decisions_applied > 0 && (
        <span className="badge ok">{tn(i.decisions_applied, '{n} appliquée', '{n} appliquées')}</span>
      )}
      {i.decisions_approved > 0 && (
        <span className="badge info">{tn(i.decisions_approved, '{n} validée', '{n} validées')}</span>
      )}
      {i.decisions_ready > 0 && <span className="badge info">{tn(i.decisions_ready, '{n} prête', '{n} prêtes')}</span>}
      {i.decisions_to_review > 0 && (
        <span className="badge warn">{t('{n} à vérifier', { n: i.decisions_to_review })}</span>
      )}
    </span>
  )
}

/** Ce qu'il reste à faire sur ce bon, en un clic. */
function NextStep({ item: i, canAct }: { item: ImportItem; canAct: boolean }) {
  if (isRunning(i.status)) {
    const done = i.pages_read + i.pages_failed
    return (
      <div className="row-progress">
        <div className="progress">
          <div style={{ width: `${i.page_count ? Math.round((done / i.page_count) * 100) : 0}%` }} />
        </div>
        <span className="muted small">{t('Lecture {done}/{total}', { done, total: i.page_count || '…' })}</span>
      </div>
    )
  }
  const step =
    i.status === 'failed'
      ? t('Voir l’erreur')
      : i.decisions_to_review > 0
        ? t('Vérifier ({n})', { n: i.decisions_to_review })
        : i.decisions_ready > 0
          ? t('Valider ({n})', { n: i.decisions_ready })
          : i.decisions_approved > 0
            ? t('Appliquer ({n})', { n: i.decisions_approved })
            : null
  if (!step) {
    return (
      <span className="badge ok">
        <Check size={13} /> {t('Terminé')}
      </span>
    )
  }
  return (
    <Link to={`/imports/${i.id}`} className="btn ghost small">
      {canAct ? step : t('Ouvrir')} <ArrowRight size={14} />
    </Link>
  )
}

function EmptyList({ started, filtered, onReset }: { started: boolean; filtered: boolean; onReset: () => void }) {
  return (
    <div className="empty-list">
      <FileSearch size={30} strokeWidth={1.2} aria-hidden />
      <strong>
        {!started
          ? t('Aucun import pour l’instant.')
          : filtered
            ? t('Aucun bon ne correspond à votre recherche.')
            : t('Rien ici pour le moment.')}
      </strong>
      {!started && <span className="muted small">{t('Déposez votre premier bon : il apparaîtra dans cette liste.')}</span>}
      {started && filtered && (
        <button className="btn ghost small" onClick={onReset}>
          {t('Effacer les filtres')}
        </button>
      )}
    </div>
  )
}
