import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { t } from '../i18n'
import { api, roleLabel, tokenStore } from '../lib/api'
import type { Tenant, Token } from '../lib/api'
import { billingQuery } from '../lib/queries'
import DeleteAccount from './DeleteAccount'

export default function Settings() {
  const { me, can } = useAuth()
  return (
    <div className="page">
      <header className="page-header">
        <p className="eyebrow">{me?.tenant.name}</p>
        <h1>{t('Paramètres')}</h1>
      </header>
      <div className="two-cols">
        {can('admin') && me && <TenantForm initialName={me.tenant.name} />}
        <PasswordForm />
      </div>
      <Organisations />
      <DeleteAccount />
    </div>
  )
}

/** Ses organisations, et la création d'une nouvelle dans la limite de la formule. */
function Organisations() {
  const { me, can, switchTenant } = useAuth()
  const queryClient = useQueryClient()
  const billing = useQuery(billingQuery)
  const [name, setName] = useState<string | null>(null) // null : formulaire fermé
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const create = useMutation({
    mutationFn: () => api<Tenant>('/tenant/organisations', { method: 'POST', body: JSON.stringify({ name }) }),
    onSuccess: (tenant) => {
      setName(null)
      setMessage({
        ok: true,
        text: t('« {name} » est créée. Ouvrez-la pour y ajouter une boutique, ou rattachez-lui des utilisateurs.', {
          name: tenant.name,
        }),
      })
      for (const key of ['me', 'billing', 'members', 'admin']) void queryClient.invalidateQueries({ queryKey: [key] })
    },
    onError: (e) => setMessage({ ok: false, text: e.message }),
  })
  const open = useMutation({
    mutationFn: switchTenant,
    onError: (e) => setMessage({ ok: false, text: e.message }),
  })

  const b = billing.data
  const owner = can('owner')
  if (!me || !b || (!owner && me.memberships.length < 2)) return null
  const left = b.max_organisations === null ? null : Math.max(0, b.max_organisations - b.organisations_used)
  const canCreate = b.can_manage && left !== 0

  return (
    <section className="card stack">
      <div className="row-between">
        <div>
          <h2 className="card-title">{t('Mes organisations')}</h2>
          {owner && (
            <p className="muted small">
              {b.managed_by ? (
                t('Pour en créer une autre, ouvrez « {name} », qui porte l’abonnement.', { name: b.managed_by })
              ) : b.max_organisations === null ? (
                t('Vous pouvez en créer autant que vous voulez. Elles partagent votre abonnement et vos crédits.')
              ) : b.max_organisations === 0 ? (
                <>
                  {t('Créer d’autres organisations est possible à partir de la formule {plan}.', {
                    plan: b.plans.find((p) => p.code === 'starter')?.name ?? 'Starter',
                  })}{' '}
                  <Link to="/abonnement">{t('Voir les formules')}</Link>
                </>
              ) : (
                <>
                  {t('En plus de la première : {used} sur {n}. Elles partagent votre abonnement et vos crédits.', {
                    used: b.organisations_used,
                    n: b.max_organisations,
                  })}{' '}
                  {left === 0 && <Link to="/abonnement">{t('Voir les formules')}</Link>}
                </>
              )}
            </p>
          )}
        </div>
        {canCreate && name === null && (
          <button
            className="btn primary"
            onClick={() => {
              setMessage(null)
              setName('')
            }}
          >
            <Plus size={16} /> {t('Nouvelle organisation')}
          </button>
        )}
      </div>
      {name !== null && (
        <form
          className="stack"
          onSubmit={(e: FormEvent) => {
            e.preventDefault()
            setMessage(null)
            create.mutate()
          }}
        >
          <label className="field">
            <span>{t('Nom de la nouvelle organisation')}</span>
            <input required autoFocus minLength={2} maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
          </label>
          <div className="actions">
            <button type="button" className="btn ghost" onClick={() => setName(null)}>
              {t('Annuler')}
            </button>
            <button className="btn primary" disabled={create.isPending}>
              {create.isPending ? t('Création…') : t('Créer l’organisation')}
            </button>
          </div>
        </form>
      )}
      {message && <div className={`alert ${message.ok ? 'success' : 'error'}`}>{message.text}</div>}
      <ul className="org-list">
        {me.memberships.map((m) => (
          <li key={m.tenant.id}>
            <span>
              {m.tenant.name} <span className="muted small">{roleLabel(m.role)}</span>
            </span>
            {m.tenant.id === me.tenant.id ? (
              <span className="badge ok">{t('Ouverte')}</span>
            ) : (
              <button className="btn ghost small" disabled={open.isPending} onClick={() => open.mutate(m.tenant.id)}>
                {t('Ouvrir')}
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  )
}

function TenantForm({ initialName }: { initialName: string }) {
  const queryClient = useQueryClient()
  const [name, setName] = useState(initialName)
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const save = useMutation({
    mutationFn: () => api<Tenant>('/tenant', { method: 'PATCH', body: JSON.stringify({ name }) }),
    onSuccess: () => {
      setMessage({ ok: true, text: t('Organisation mise à jour.') })
      void queryClient.invalidateQueries({ queryKey: ['me'] })
    },
    onError: (e) => setMessage({ ok: false, text: e.message }),
  })

  return (
    <form
      className="card stack"
      onSubmit={(e: FormEvent) => {
        e.preventDefault()
        save.mutate()
      }}
    >
      <h2 className="card-title">{t('Organisation')}</h2>
      <label className="field">
        <span>{t('Nom')}</span>
        <input required minLength={2} value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      {message && <div className={`alert ${message.ok ? 'success' : 'error'}`}>{message.text}</div>}
      <button className="btn primary" disabled={save.isPending}>
        {t('Enregistrer')}
      </button>
    </form>
  )
}

function PasswordForm() {
  const [form, setForm] = useState({ current_password: '', new_password: '', confirm: '' })
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null)
  const save = useMutation({
    mutationFn: () =>
      api<Token>('/auth/change-password', {
        method: 'POST',
        body: JSON.stringify({ current_password: form.current_password, new_password: form.new_password }),
      }),
    onSuccess: (token) => {
      tokenStore.set(token.access_token) // les autres sessions sont fermées, celle-ci continue
      setForm({ current_password: '', new_password: '', confirm: '' })
      setMessage({ ok: true, text: t('Mot de passe modifié. Vos autres sessions sont fermées.') })
    },
    onError: (e) => setMessage({ ok: false, text: e.message }),
  })

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    if (form.new_password !== form.confirm) {
      setMessage({ ok: false, text: t('La confirmation ne correspond pas.') })
      return
    }
    save.mutate()
  }

  return (
    <form className="card stack" onSubmit={onSubmit}>
      <h2 className="card-title">{t('Mon mot de passe')}</h2>
      <label className="field">
        <span>{t('Mot de passe actuel')}</span>
        <input
          type="password"
          autoComplete="current-password"
          required
          value={form.current_password}
          onChange={(e) => setForm({ ...form, current_password: e.target.value })}
        />
      </label>
      <label className="field">
        <span>{t('Nouveau mot de passe (10 caractères min.)')}</span>
        <input
          type="password"
          autoComplete="new-password"
          minLength={10}
          required
          value={form.new_password}
          onChange={(e) => setForm({ ...form, new_password: e.target.value })}
        />
      </label>
      <label className="field">
        <span>{t('Confirmer')}</span>
        <input
          type="password"
          autoComplete="new-password"
          required
          value={form.confirm}
          onChange={(e) => setForm({ ...form, confirm: e.target.value })}
        />
      </label>
      {message && <div className={`alert ${message.ok ? 'success' : 'error'}`}>{message.text}</div>}
      <button className="btn primary" disabled={save.isPending}>
        {t('Modifier')}
      </button>
    </form>
  )
}
