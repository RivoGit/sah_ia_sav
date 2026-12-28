import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronRight, Plus, Store } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { t } from '../i18n'
import { api } from '../lib/api'
import { shopsQuery } from '../lib/queries'
import { PLATFORMS } from '../lib/shops'
import type { Platform, Shop, ShopDetail } from '../lib/shops'
import Loader from '../components/Loader'

export function ConnectionBadge({ shop }: { shop: Shop }) {
  if (shop.last_check_ok === true) return <span className="badge ok">{t('Connectée')}</span>
  if (shop.last_check_ok === false) return <span className="badge off">{t('Erreur de connexion')}</span>
  return <span className="badge soft">{t('Non testée')}</span>
}

export default function Shops() {
  const { me, can } = useAuth()
  const [showForm, setShowForm] = useState(false)
  const shops = useQuery(shopsQuery)

  return (
    <div className="page">
      <header className="page-header row">
        <div>
          <p className="eyebrow">{me?.tenant.name}</p>
          <h1>{t('Boutiques')}</h1>
        </div>
        {can('admin') && !showForm && (
          <button className="btn primary" onClick={() => setShowForm(true)}>
            <Plus size={16} /> {t('Ajouter une boutique')}
          </button>
        )}
      </header>

      {showForm && <NewShopForm onCancel={() => setShowForm(false)} />}

      {shops.isPending ? (
        <Loader />
      ) : shops.isError ? (
        <p className="alert error">{shops.error.message}</p>
      ) : shops.data.length === 0 ? (
        !showForm && (
          <section className="card empty">
            <Store size={28} color="var(--brand)" />
            <h2 className="card-title">{t('Aucune boutique connectée')}</h2>
            <p className="muted">
              {t(
                'Ajoutez votre boutique PrestaShop, WooCommerce ou Shopify avec l’adresse du site et une clé d’accès. Les statuts de commande seront ensuite lus directement dans la boutique.',
              )}
            </p>
          </section>
        )
      ) : (
        <div className="shop-list">
          {shops.data.map((s) => (
            <Link key={s.id} to={`/boutiques/${s.id}`} className="card shop-item">
              <div>
                <div className="shop-name">
                  {s.name} {!s.is_active && <span className="badge off">{t('Désactivée')}</span>}
                </div>
                <div className="muted small">{s.base_url} · {PLATFORMS[s.platform].label}</div>
              </div>
              <div className="shop-flags">
                <ConnectionBadge shop={s} />
                {s.status_total_id && s.status_partial_id ? (
                  <span className="badge ok">{t('Statuts choisis')}</span>
                ) : (
                  <span className="badge soft">{t('Statuts à choisir')}</span>
                )}
              </div>
              <ChevronRight size={18} className="muted" />
            </Link>
          ))}
        </div>
      )}
    </div>
  )
}

function NewShopForm({ onCancel }: { onCancel: () => void }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const [form, setForm] = useState({
    name: '',
    platform: 'prestashop' as Platform,
    base_url: 'https://',
    api_key: '',
    api_secret: '',
  })
  const info = PLATFORMS[form.platform]
  const [error, setError] = useState<string | null>(null)
  const create = useMutation({
    mutationFn: () =>
      api<ShopDetail>('/shops', {
        method: 'POST',
        body: JSON.stringify({ ...form, api_secret: info.secretLabel ? form.api_secret : null }),
      }),
    onSuccess: (shop) => {
      void queryClient.invalidateQueries({ queryKey: ['shops'] })
      navigate(`/boutiques/${shop.id}`)
    },
    onError: (e) => setError(e.message),
  })

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    create.mutate()
  }

  return (
    <form className="card form-grid" onSubmit={onSubmit}>
      <h2 className="card-title span-2">{t('Nouvelle boutique')}</h2>
      <div className="span-2 platform-pick" role="radiogroup" aria-label={t('Plateforme')}>
        {(Object.keys(PLATFORMS) as Platform[]).map((p) => (
          <button
            type="button"
            key={p}
            role="radio"
            aria-checked={form.platform === p}
            className={`platform-option ${form.platform === p ? 'active' : ''}`}
            onClick={() => setForm({ ...form, platform: p })}
          >
            {PLATFORMS[p].label}
          </button>
        ))}
      </div>
      <label className="field">
        <span>{t('Nom')}</span>
        <input
          required
          minLength={2}
          placeholder="Galerie-Chic"
          value={form.name}
          onChange={(e) => setForm({ ...form, name: e.target.value })}
        />
      </label>
      <label className="field">
        <span>{t('Adresse de la boutique')}</span>
        <input
          required
          type="url"
          placeholder={info.urlPlaceholder}
          value={form.base_url}
          onChange={(e) => setForm({ ...form, base_url: e.target.value })}
        />
      </label>
      <label className={`field ${info.secretLabel ? '' : 'span-2'}`}>
        <span>{info.keyLabel}</span>
        <input
          required
          type="password"
          autoComplete="off"
          minLength={8}
          value={form.api_key}
          onChange={(e) => setForm({ ...form, api_key: e.target.value })}
        />
      </label>
      {info.secretLabel && (
        <label className="field">
          <span>{info.secretLabel}</span>
          <input
            required
            type="password"
            autoComplete="off"
            value={form.api_secret}
            onChange={(e) => setForm({ ...form, api_secret: e.target.value })}
          />
        </label>
      )}
      <small className="muted span-2">
        {info.keyHelp} {t('Les clés sont chiffrées et ne sont plus jamais affichées.')}
      </small>
      {error && <div className="alert error span-2">{error}</div>}
      <div className="span-2 actions">
        <button type="button" className="btn ghost" onClick={onCancel}>
          {t('Annuler')}
        </button>
        <button className="btn primary" disabled={create.isPending}>
          {create.isPending ? t('Enregistrement…') : t('Enregistrer')}
        </button>
      </div>
    </form>
  )
}
