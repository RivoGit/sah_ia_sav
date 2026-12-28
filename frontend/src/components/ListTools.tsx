import { ChevronLeft, ChevronRight, RotateCcw, Search, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { num, t } from '../i18n'
import type { Person } from '../lib/imports'
import type { Shop } from '../lib/shops'

/** Filtres gardés dans l'adresse : ils restent après un retour en arrière et se partagent par lien. */
export function useListParams() {
  const [params, setParams] = useSearchParams()
  const get = (key: string) => params.get(key) ?? ''
  const set = (changes: Record<string, string>) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        if (!('page' in changes)) next.delete('page') // un filtre change : retour à la première page
        for (const [key, value] of Object.entries(changes)) {
          if (value) next.set(key, value)
          else next.delete(key)
        }
        return next
      },
      { replace: true },
    )
  const page = Math.max(1, Number(get('page')) || 1)
  const filtered = ['q', 'shop', 'user', 'period', 'from', 'to'].some((key) => get(key))
  const reset = () => set({ q: '', shop: '', user: '', period: '', from: '', to: '' })
  return { get, set, page, filtered, reset }
}

export type ListParams = ReturnType<typeof useListParams>

const midnight = (daysAgo = 0) => {
  const d = new Date()
  d.setHours(0, 0, 0, 0)
  d.setDate(d.getDate() - daysAgo)
  return d
}

/** Bornes de la période choisie, à l'heure de l'utilisateur. */
function periodRange({ get }: ListParams): { since?: string; until?: string } {
  const period = get('period')
  if (period === 'today') return { since: midnight().toISOString() }
  if (period === '7d') return { since: midnight(6).toISOString() }
  if (period === '30d') return { since: midnight(29).toISOString() }
  if (period === 'month') {
    const d = midnight()
    d.setDate(1)
    return { since: d.toISOString() }
  }
  if (period !== 'custom') return {}
  const day = (value: string, plus = 0) => {
    const [y, m, d] = value.split('-').map(Number)
    const date = new Date(y, m - 1, d + plus)
    return Number.isNaN(date.getTime()) ? undefined : date.toISOString()
  }
  return { since: get('from') ? day(get('from')) : undefined, until: get('to') ? day(get('to'), 1) : undefined }
}

/** Paramètres communs aux deux listes, prêts pour le serveur. */
export function listQuery(list: ListParams, extra: Record<string, string | number | undefined>) {
  const { since, until } = periodRange(list)
  const values = { q: list.get('q'), shop_id: list.get('shop'), user_id: list.get('user'), since, until, ...extra }
  const query = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) if (value) query.set(key, String(value))
  return query.toString()
}

export function SearchBox({ value, placeholder, onChange }: { value: string; placeholder: string; onChange: (v: string) => void }) {
  const [text, setText] = useState(value)
  const [sent, setSent] = useState(value)
  // Valeur changée ailleurs (« Effacer les filtres », retour en arrière) : le champ suit.
  if (value !== sent) {
    setSent(value)
    setText(value)
  }
  useEffect(() => {
    if (text.trim() === value) return
    const timer = setTimeout(() => {
      setSent(text.trim())
      onChange(text.trim())
    }, 300)
    return () => clearTimeout(timer)
  })
  return (
    <div className="search-box">
      <Search size={16} strokeWidth={1.6} aria-hidden />
      <input
        type="search"
        value={text}
        maxLength={100}
        placeholder={placeholder}
        aria-label={placeholder}
        onChange={(e) => setText(e.target.value)}
      />
      {text && (
        <button type="button" className="icon-btn" onClick={() => setText('')} aria-label={t('Effacer la recherche')}>
          <X size={15} />
        </button>
      )}
    </div>
  )
}

/** Recherche, boutique, personne, période : la même barre pour les bons et pour l'historique. */
export function FilterBar({
  list,
  placeholder,
  shops,
  people,
  children,
}: {
  list: ListParams
  placeholder: string
  shops: Shop[]
  people: Person[]
  children?: ReactNode
}) {
  return (
    <div className="filter-bar">
      <SearchBox value={list.get('q')} placeholder={placeholder} onChange={(q) => list.set({ q })} />
      {(shops.length > 1 || list.get('shop')) && (
        <select value={list.get('shop')} onChange={(e) => list.set({ shop: e.target.value })} aria-label={t('Boutique')}>
          <option value="">{t('Toutes les boutiques')}</option>
          {shops.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}
            </option>
          ))}
        </select>
      )}
      {(people.length > 1 || list.get('user')) && (
        <select value={list.get('user')} onChange={(e) => list.set({ user: e.target.value })} aria-label={t('Personne')}>
          <option value="">{t('Toute l’équipe')}</option>
          {people.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      )}
      <select
        value={list.get('period')}
        onChange={(e) => list.set({ period: e.target.value, from: '', to: '' })}
        aria-label={t('Période')}
      >
        <option value="">{t('Toutes les dates')}</option>
        <option value="today">{t('Aujourd’hui')}</option>
        <option value="7d">{t('7 derniers jours')}</option>
        <option value="30d">{t('30 derniers jours')}</option>
        <option value="month">{t('Ce mois-ci')}</option>
        <option value="custom">{t('Choisir les dates…')}</option>
      </select>
      {list.get('period') === 'custom' && (
        <span className="date-range">
          <input
            type="date"
            value={list.get('from')}
            max={list.get('to') || undefined}
            onChange={(e) => list.set({ from: e.target.value })}
            aria-label={t('Du')}
          />
          <span className="muted">→</span>
          <input
            type="date"
            value={list.get('to')}
            min={list.get('from') || undefined}
            onChange={(e) => list.set({ to: e.target.value })}
            aria-label={t('Au')}
          />
        </span>
      )}
      {children}
      {list.filtered && (
        <button type="button" className="btn ghost small" onClick={list.reset}>
          <RotateCcw size={14} /> {t('Effacer les filtres')}
        </button>
      )}
    </div>
  )
}

export function Pager({
  page,
  pageSize,
  total,
  onPage,
}: {
  page: number
  pageSize: number
  total: number
  onPage: (page: number) => void
}) {
  const last = Math.max(1, Math.ceil(total / pageSize))
  if (total === 0) return null
  return (
    <nav className="pager" aria-label={t('Pages')}>
      <span className="muted small">
        {t('{from}–{to} sur {total}', {
          from: num((page - 1) * pageSize + 1),
          to: num(Math.min(page * pageSize, total)),
          total: num(total),
        })}
      </span>
      {last > 1 && (
        <span className="pager-buttons">
          <button className="icon-btn" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label={t('Page précédente')}>
            <ChevronLeft size={17} />
          </button>
          <span className="small">
            {num(page)} / {num(last)}
          </span>
          <button className="icon-btn" disabled={page >= last} onClick={() => onPage(page + 1)} aria-label={t('Page suivante')}>
            <ChevronRight size={17} />
          </button>
        </span>
      )}
    </nav>
  )
}
