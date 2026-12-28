import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, CheckCircle2, RefreshCw, Search, Trash2, XCircle } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { t } from '../i18n'
import { api } from '../lib/api'
import { CHECK_LABELS, formatDateTime, PLATFORMS } from '../lib/shops'
import type { ConnectionTest, Lookup, LookupMatch, ShopDetail as Detail } from '../lib/shops'
import { strategyLabel } from '../lib/imports'
import { ConnectionBadge } from './Shops'
import Loader from '../components/Loader'

export default function ShopDetail() {
  const { id = '' } = useParams()
  const { can } = useAuth()
  const isAdmin = can('admin')
  const shop = useQuery({ queryKey: ['shop', id], queryFn: () => api<Detail>(`/shops/${id}`) })

  if (shop.isPending) return <div className="page"><Loader /></div>
  if (shop.isError)
    return (
      <div className="page">
        <p className="alert error">{shop.error.message}</p>
      </div>
    )
  const s = shop.data

  return (
    <div className="page">
      <header className="page-header">
        <Link to="/boutiques" className="back-link">
          <ArrowLeft size={16} /> {t('Boutiques')}
        </Link>
        <h1>{s.name}</h1>
        <div className="shop-flags">
          <ConnectionBadge shop={s} />
          <span className="muted small">{s.base_url} · {PLATFORMS[s.platform].label}</span>
        </div>
      </header>

      <div className="stack-lg">
        <ConnectionCard shop={s} isAdmin={isAdmin} />
        <StatusesCard shop={s} isAdmin={isAdmin} />
        <LookupCard shop={s} isAdmin={isAdmin} canTest={can('agent')} />
        {isAdmin && <DangerCard shop={s} />}
      </div>
    </div>
  )
}

function useSaveShop(id: string) {
  const queryClient = useQueryClient()
  return (data: Detail) => {
    queryClient.setQueryData(['shop', id], data)
    void queryClient.invalidateQueries({ queryKey: ['shops'] })
  }
}

/* ---------- 1. Connexion ---------- */
function ConnectionCard({ shop, isAdmin }: { shop: Detail; isAdmin: boolean }) {
  const queryClient = useQueryClient()
  const save = useSaveShop(shop.id)
  const [result, setResult] = useState<ConnectionTest | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [editing, setEditing] = useState(false)
  const info = PLATFORMS[shop.platform]
  const [form, setForm] = useState({ base_url: shop.base_url, api_key: '', api_secret: '' })

  const test = useMutation({
    mutationFn: () => api<ConnectionTest>(`/shops/${shop.id}/test`, { method: 'POST' }),
    onSuccess: (r) => {
      setResult(r)
      void queryClient.invalidateQueries({ queryKey: ['shop', shop.id] })
      void queryClient.invalidateQueries({ queryKey: ['shops'] })
    },
    onError: (e) => setError(e.message),
  })
  const update = useMutation({
    mutationFn: () =>
      api<Detail>(`/shops/${shop.id}`, {
        method: 'PATCH',
        body: JSON.stringify({
          base_url: form.base_url,
          ...(form.api_key ? { api_key: form.api_key } : {}),
          ...(form.api_secret ? { api_secret: form.api_secret } : {}),
        }),
      }),
    onSuccess: (d) => {
      save(d)
      setEditing(false)
      setResult(null)
      setForm({ base_url: d.base_url, api_key: '', api_secret: '' })
    },
    onError: (e) => setError(e.message),
  })

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    update.mutate()
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <p className="step-label">1 · {t('Connexion')}</p>
          <h2 className="card-title">{t('Accès à la boutique {platform}', { platform: info.label })}</h2>
        </div>
        {isAdmin && (
          <button
            className="btn primary"
            disabled={test.isPending}
            onClick={() => {
              setError(null)
              test.mutate()
            }}
          >
            {test.isPending ? t('Test en cours…') : t('Tester la connexion')}
          </button>
        )}
      </div>

      {editing ? (
        <form className="form-grid" onSubmit={onSubmit}>
          <label className="field">
            <span>{t('Adresse de la boutique')}</span>
            <input
              type="url"
              required
              value={form.base_url}
              onChange={(e) => setForm({ ...form, base_url: e.target.value })}
            />
          </label>
          <label className="field">
            <span>{t('{label} : nouvelle valeur (vide = garder l’actuelle)', { label: info.keyLabel })}</span>
            <input
              type="password"
              autoComplete="off"
              minLength={8}
              value={form.api_key}
              onChange={(e) => setForm({ ...form, api_key: e.target.value })}
            />
          </label>
          {info.secretLabel && (
            <label className="field">
              <span>{t('{label} : nouvelle valeur (vide = garder l’actuel)', { label: info.secretLabel })}</span>
              <input
                type="password"
                autoComplete="off"
                value={form.api_secret}
                onChange={(e) => setForm({ ...form, api_secret: e.target.value })}
              />
            </label>
          )}
          <div className="span-2 actions">
            <button type="button" className="btn ghost" onClick={() => setEditing(false)}>
              {t('Annuler')}
            </button>
            <button className="btn primary" disabled={update.isPending}>
              {t('Enregistrer')}
            </button>
          </div>
        </form>
      ) : (
        <dl className="facts">
          <div>
            <dt>{t('Adresse')}</dt>
            <dd>{shop.base_url}</dd>
          </div>
          <div>
            <dt>{info.keyLabel}</dt>
            <dd>
              <code>{shop.api_key_hint}</code> {t('(chiffrée)')}
            </dd>
          </div>
          {info.secretLabel && (
            <div>
              <dt>{info.secretLabel}</dt>
              <dd>{shop.api_secret_set ? t('enregistré (chiffré)') : <span className="warn-text">{t('manquant')}</span>}</dd>
            </div>
          )}
          <div>
            <dt>{t('Dernier test')}</dt>
            <dd>{formatDateTime(shop.last_checked_at)}</dd>
          </div>
          {isAdmin && (
            <div>
              <dt>&nbsp;</dt>
              <dd>
                <button className="link-btn" onClick={() => setEditing(true)}>
                  {t('Modifier l’adresse ou la clé')}
                </button>
              </dd>
            </div>
          )}
        </dl>
      )}

      {result && (
        <div className={`alert ${result.ok ? 'success' : 'error'}`}>
          <strong>{result.message}</strong>
          <ul className="check-list">
            {Object.entries(result.checks).map(([k, ok]) => (
              <li key={k}>
                {ok ? <CheckCircle2 size={15} /> : <XCircle size={15} />} {CHECK_LABELS[k] ?? k}
              </li>
            ))}
          </ul>
        </div>
      )}
      {!result && shop.last_check_ok === false && shop.last_error && (
        <div className="alert error">{shop.last_error}</div>
      )}
      {error && <div className="alert error">{error}</div>}
    </section>
  )
}

/* ---------- 2. Statuts ---------- */
function StatusesCard({ shop, isAdmin }: { shop: Detail; isAdmin: boolean }) {
  const save = useSaveShop(shop.id)
  const [error, setError] = useState<string | null>(null)
  const [saved, setSaved] = useState(false)
  const [total, setTotal] = useState<number | ''>('')
  const [partial, setPartial] = useState<number | ''>('')

  useEffect(() => {
    setTotal(shop.status_total_id ?? shop.suggested_total_id ?? '')
    setPartial(shop.status_partial_id ?? shop.suggested_partial_id ?? '')
  }, [shop.status_total_id, shop.status_partial_id, shop.suggested_total_id, shop.suggested_partial_id])

  const sync = useMutation({
    mutationFn: () => api<Detail>(`/shops/${shop.id}/sync-states`, { method: 'POST' }),
    onSuccess: save,
    onError: (e) => setError(e.message),
  })
  const update = useMutation({
    mutationFn: () =>
      api<Detail>(`/shops/${shop.id}`, {
        method: 'PATCH',
        body: JSON.stringify({ status_total_id: total || null, status_partial_id: partial || null }),
      }),
    onSuccess: (d) => {
      save(d)
      setSaved(true)
    },
    onError: (e) => setError(e.message),
  })

  const notify = useMutation({
    mutationFn: (value: boolean) =>
      api<Detail>(`/shops/${shop.id}`, { method: 'PATCH', body: JSON.stringify({ notify_customer: value }) }),
    onSuccess: save,
    onError: (e) => setError(e.message),
  })

  const hasStates = shop.states.length > 0
  const dirty = total !== (shop.status_total_id ?? '') || partial !== (shop.status_partial_id ?? '')
  const isSuggestion = (value: number | '', chosen: number | null) => value !== '' && chosen === null

  function stateSelect(
    label: string,
    value: number | '',
    chosen: number | null,
    onChange: (v: number | '') => void,
  ) {
    return (
      <label className="field">
        <span>
          {label} {isSuggestion(value, chosen) && <span className="badge soft">{t('suggestion')}</span>}
        </span>
        <select
          disabled={!isAdmin}
          value={value}
          onChange={(e) => {
            setSaved(false)
            onChange(e.target.value ? Number(e.target.value) : '')
          }}
        >
          <option value="">{t('— Choisir un statut —')}</option>
          {shop.states.map((st) => (
            <option key={st.external_id} value={st.external_id}>
              {st.name} (ID {st.external_id})
            </option>
          ))}
        </select>
      </label>
    )
  }

  return (
    <section className="card">
      <div className="card-head">
        <div>
          <p className="step-label">2 · {t('Statuts')}</p>
          <h2 className="card-title">{t('Statuts appliqués après la décision')}</h2>
        </div>
        {isAdmin && (
          <button
            className="btn ghost"
            disabled={sync.isPending}
            onClick={() => {
              setError(null)
              sync.mutate()
            }}
          >
            <RefreshCw size={15} /> {hasStates ? t('Relire les statuts') : t('Importer les statuts')}
          </button>
        )}
      </div>
      <p className="muted small">
        {PLATFORMS[shop.platform].statusHelp}{' '}
        {shop.states_synced_at && t('Dernière lecture : {date}.', { date: formatDateTime(shop.states_synced_at) })}
      </p>

      {!hasStates ? (
        <p className="alert soft">{t('Importez les statuts de la boutique pour pouvoir les choisir.')}</p>
      ) : (
        <>
          <div className="form-grid">
            {stateSelect(t('Remboursement total'), total, shop.status_total_id, setTotal)}
            {stateSelect(t('Remboursement partiel'), partial, shop.status_partial_id, setPartial)}
            {PLATFORMS[shop.platform].emailHelp && (
            <label className="span-2 check-line">
              <input
                type="checkbox"
                checked={shop.notify_customer}
                disabled={!isAdmin || notify.isPending}
                onChange={(e) => {
                  setError(null)
                  notify.mutate(e.target.checked)
                }}
              />
              <span>
                {t('Prévenir le client par e-mail lors du changement de statut')}
                <span className="muted small block">
                  {PLATFORMS[shop.platform].emailHelp} {t('Désactivé par défaut.')}
                </span>
              </span>
            </label>
            )}
            {isAdmin && (
              <div className="span-2 actions">
                {saved && !dirty && <span className="ok-text">{t('Enregistré')}</span>}
                <button
                  className="btn primary"
                  disabled={!dirty || update.isPending}
                  onClick={() => {
                    setError(null)
                    update.mutate()
                  }}
                >
                  {t('Enregistrer les statuts')}
                </button>
              </div>
            )}
          </div>
          <details className="states-details">
            <summary>{t('Voir les {n} statuts de la boutique', { n: shop.states.length })}</summary>
            <table className="table compact">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>{t('Nom')}</th>
                  <th>{t('Payé')}</th>
                  <th>{t('Expédié')}</th>
                </tr>
              </thead>
              <tbody>
                {shop.states.map((st) => (
                  <tr key={st.external_id}>
                    <td>{st.external_id}</td>
                    <td>
                      <span className="state-dot" style={{ background: st.color ?? 'var(--line)' }} />
                      {st.name}
                      {st.external_id === shop.status_total_id && <span className="badge ok">{t('total')}</span>}
                      {st.external_id === shop.status_partial_id && (
                        <span className="badge ok">{t('partiel')}</span>
                      )}
                    </td>
                    <td>{st.paid ? t('oui') : '—'}</td>
                    <td>{st.shipped ? t('oui') : '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
      {error && <div className="alert error">{error}</div>}
    </section>
  )
}

/* ---------- 3. Recherche de commande ---------- */
// Textes traduits à l'affichage ({t(m.label)}).
const METHODS = [
  { label: 'Identifiant de commande', hint: 'L’ID interne de la commande (ex. 4 ou 1000002).' },
  {
    label: 'Référence / numéro de commande',
    hint: 'Le numéro est la référence affichée (PrestaShop : 9 lettres ; WooCommerce, Shopify : #1001).',
  },
  {
    label: 'Numéro de commande marketplace',
    hint: 'Le numéro Zalando, s’il est enregistré dans un champ de la commande (à préciser ci-dessous).',
  },
]

function LookupCard({ shop, isAdmin, canTest }: { shop: Detail; isAdmin: boolean; canTest: boolean }) {
  const save = useSaveShop(shop.id)
  const [form, setForm] = useState({
    lookup_field: shop.lookup_field,
    lookup_match: shop.lookup_match,
  })
  const [error, setError] = useState<string | null>(null)
  const [number, setNumber] = useState('')
  const [result, setResult] = useState<Lookup | null>(null)

  const dirty = form.lookup_field !== shop.lookup_field || form.lookup_match !== shop.lookup_match

  const update = useMutation({
    mutationFn: () => api<Detail>(`/shops/${shop.id}`, { method: 'PATCH', body: JSON.stringify(form) }),
    onSuccess: (d) => {
      save(d)
      setResult(null)
    },
    onError: (e) => setError(e.message),
  })
  const lookup = useMutation({
    mutationFn: () => api<Lookup>(`/shops/${shop.id}/lookup?number=${encodeURIComponent(number.trim())}`),
    onSuccess: setResult,
    onError: (e) => {
      setResult(null)
      setError(e.message)
    },
  })

  return (
    <section className="card">
      <p className="step-label">3 · {t('Recherche')}</p>
      <h2 className="card-title">{t('Retrouver la commande à partir du bon')}</h2>
      <p className="muted small">
        {t(
          'Les trois méthodes sont toujours essayées, ici comme à la lecture des bons. Une commande n’est confirmée que si un article (EAN, référence) ou le total correspond au bon.',
        )}
      </p>

      <ul className="radio-list method-list">
        {METHODS.map((m) => (
          <li key={m.label} className="radio-item">
            <CheckCircle2 size={16} />
            <span>
              <strong>{t(m.label)}</strong>
              <small className="muted">{t(m.hint)}</small>
            </span>
          </li>
        ))}
      </ul>

      <div className="form-grid">
        <label className="field">
          <span>{t('Champ du numéro marketplace (facultatif)')}</span>
          <input
            disabled={!isAdmin}
            placeholder={t('ex. {value}', { value: PLATFORMS[shop.platform].fieldPlaceholder })}
            value={form.lookup_field}
            onChange={(e) =>
              setForm({
                ...form,
                lookup_field: shop.platform === 'prestashop' ? e.target.value.toLowerCase() : e.target.value,
              })
            }
          />
          <small className="muted">
            {PLATFORMS[shop.platform].fieldHelp} {t('Laissez vide si vous ne savez pas : les champs habituels sont essayés.')}
          </small>
        </label>
        <label className="field">
          <span>{t('Correspondance')}</span>
          <select
            disabled={!isAdmin || !form.lookup_field}
            value={form.lookup_match}
            onChange={(e) => setForm({ ...form, lookup_match: e.target.value as LookupMatch })}
          >
            <option value="exact">{t('Valeur exacte')}</option>
            <option value="contains">{t('Le champ contient le numéro')}</option>
          </select>
        </label>
      </div>

      {isAdmin && (
        <div className="actions">
          <button
            className="btn primary"
            disabled={!dirty || update.isPending}
            onClick={() => {
              setError(null)
              update.mutate()
            }}
          >
            {t('Enregistrer la recherche')}
          </button>
        </div>
      )}

      {canTest && (
        <form
          className="lookup-test"
          onSubmit={(e) => {
            e.preventDefault()
            setError(null)
            lookup.mutate()
          }}
        >
          <label className="field grow">
            <span>{t('Tester avec un numéro lu sur un bon')}</span>
            <input
              required
              maxLength={64}
              placeholder={t('ex. {value}', { value: '10100000000001' })}
              value={number}
              onChange={(e) => setNumber(e.target.value)}
            />
          </label>
          <button
            className="btn ghost"
            disabled={lookup.isPending || dirty}
            title={dirty ? t('Enregistrez d’abord la recherche') : undefined}
          >
            <Search size={15} /> {lookup.isPending ? t('Recherche…') : t('Chercher')}
          </button>
        </form>
      )}

      {result && (
        <div className={`alert ${result.orders.length === 1 ? 'success' : 'soft'}`}>
          <strong>{result.message}</strong>
          {result.orders.length > 0 && (
            <table className="table compact">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>{t('Référence')}</th>
                  <th>{t('Date')}</th>
                  <th>{t('Total payé')}</th>
                  <th>{t('Statut actuel')}</th>
                  <th>{t('Trouvée avec')}</th>
                </tr>
              </thead>
              <tbody>
                {result.orders.map((o) => (
                  <tr key={o.external_id}>
                    <td>{o.external_id}</td>
                    <td>{o.reference ?? '—'}</td>
                    <td>{o.date_add ?? '—'}</td>
                    <td>{o.total_paid ? Number(o.total_paid).toFixed(2) : '—'}</td>
                    <td>{o.current_state_name ?? o.current_state_id ?? '—'}</td>
                    <td>{strategyLabel(o.strategy)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <p className="muted small">
            {t('Méthodes essayées : {list}', {
              list: result.attempts
                .map((a) => strategyLabel(a.strategy) + (a.error ? ` (${t('indisponible dans cette boutique')})` : ''))
                .join(' · '),
            })}
          </p>
        </div>
      )}
      {error && <div className="alert error">{error}</div>}
    </section>
  )
}

/* ---------- Suppression ---------- */
function DangerCard({ shop }: { shop: Detail }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [error, setError] = useState<string | null>(null)
  const remove = useMutation({
    mutationFn: () => api<void>(`/shops/${shop.id}`, { method: 'DELETE' }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['shops'] })
      navigate('/boutiques')
    },
    onError: (e) => setError(e.message),
  })

  return (
    <section className="card danger-card">
      <div className="card-head">
        <div>
          <h2 className="card-title">{t('Retirer la boutique')}</h2>
          <p className="muted small">
            {t('Supprime la connexion et la clé enregistrée. Rien n’est modifié dans la boutique.')}
          </p>
        </div>
        <button
          className="btn ghost danger"
          disabled={remove.isPending}
          onClick={() => {
            if (window.confirm(t('Retirer la boutique « {name} » ?', { name: shop.name }))) remove.mutate()
          }}
        >
          <Trash2 size={15} /> {t('Retirer')}
        </button>
      </div>
      {error && <div className="alert error">{error}</div>}
    </section>
  )
}
