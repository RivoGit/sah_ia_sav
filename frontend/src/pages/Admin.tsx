import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Building2, CreditCard, Gift, MailCheck, ShieldCheck, SlidersHorizontal, Users, X } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { date, num, t, tn } from '../i18n'
import { Pager, SearchBox } from '../components/ListTools'
import { api, roleLabel } from '../lib/api'
import type { Member, Role } from '../lib/api'
import { planName, STATUS_LABEL, usePlatformSettings } from '../lib/billing'
import type { PlanCode, SubscriptionStatus } from '../lib/billing'
import { GeneralPanel, PlansPanel } from './PlatformSettings'
import { slide } from '../lib/motion'
import { tenantsQuery } from '../lib/queries'
import Loader from '../components/Loader'

interface TenantRow {
  id: string
  name: string
  slug: string
  is_active: boolean
  created_at: string
  plan: PlanCode
  plan_name: string
  status: SubscriptionStatus
  provider: string | null
  balance: number
  unlimited: boolean
  used_this_month: number
  users: number
  shops: number
  imports: number
  /** Organisation dont elle utilise l'abonnement et les crédits. */
  parent_name: string | null
  /** Members whose email address is not confirmed yet: the admin can approve them in the members panel. */
  unverified: number
}

export interface TenantsPage {
  items: TenantRow[]
  total: number
  page: number
  page_size: number
  used_this_month: number
}

const TABS = [
  { code: 'organisations', label: 'Organisations', icon: Building2 },
  { code: 'abonnements', label: 'Abonnements', icon: CreditCard },
  { code: 'reglages', label: 'Réglages', icon: SlidersHorizontal },
] as const

/** Console de l'administrateur de la plateforme : clients, formules et réglages. */
export default function Admin() {
  const { me } = useAuth()
  const [params, setParams] = useSearchParams()
  const tab = TABS.find((item) => item.code === params.get('onglet'))?.code ?? 'organisations'

  if (me && !me.user.is_superadmin) return <Navigate to="/" replace />
  return (
    <div className="page">
      <header className="page-header">
        <p className="eyebrow">
          <ShieldCheck size={14} /> {t('Administration SAH-IA')}
        </p>
        <h1>{t('Plateforme')}</h1>
        <p className="lead">{t('Vos clients, votre offre et le fonctionnement de l’application.')}</p>
      </header>
      <nav className="view-switch" ref={slide} aria-label={t('Plateforme')}>
        {TABS.map(({ code, label, icon: Icon }) => (
          <button
            key={code}
            className={code === tab ? 'on' : ''}
            aria-current={code === tab ? 'page' : undefined}
            onClick={() => setParams(code === 'organisations' ? {} : { onglet: code }, { replace: true })}
          >
            <Icon size={15} aria-hidden /> {t(label)}
          </button>
        ))}
      </nav>
      {tab === 'organisations' ? <Tenants /> : tab === 'abonnements' ? <PlansPanel /> : <GeneralPanel />}
    </div>
  )
}

function Tenants() {
  const { me } = useAuth()
  const plans = usePlatformSettings().data?.plans
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const [granting, setGranting] = useState<TenantRow | null>(null)
  const [rolesOf, setRolesOf] = useState<TenantRow | null>(null)
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const tenants = useQuery({
    ...tenantsQuery(q, page),
    placeholderData: keepPreviousData,
  })
  const update = useMutation({
    mutationFn: ({ id, body }: { id: string; body: Record<string, unknown> }) =>
      api(`/admin/tenants/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['admin'] })
      void queryClient.invalidateQueries({ queryKey: ['billing'] })
    },
    onError: (e) => setError(e.message),
  })

  const rows = tenants.data?.items ?? []

  return (
    <>
      {tenants.data && (
        <p className="muted">
          {tn(tenants.data.total, '{n} organisation', '{n} organisations')} ·{' '}
          {tn(tenants.data.used_this_month, '{n} page lue ce mois-ci.', '{n} pages lues ce mois-ci.')}
        </p>
      )}
      <div className="filter-bar">
        <SearchBox
          value={q}
          placeholder={t('Rechercher une organisation')}
          onChange={(value) => {
            setQ(value)
            setPage(1)
          }}
        />
      </div>
      {error && <div className="alert error" onClick={() => setError(null)}>{error}</div>}
      {granting && (
        <GrantForm
          tenant={granting}
          onDone={() => {
            setGranting(null)
            void queryClient.invalidateQueries({ queryKey: ['admin'] })
            void queryClient.invalidateQueries({ queryKey: ['billing'] })
          }}
        />
      )}
      {rolesOf && <TenantMembers tenant={rolesOf} onClose={() => setRolesOf(null)} />}

      <section className="card table-card">
        {tenants.isPending ? (
          <Loader />
        ) : tenants.isError ? (
          <p className="alert error">{tenants.error.message}</p>
        ) : (
          <table className="table">
            <thead>
              <tr>
                <th>{t('Organisation')}</th>
                <th>{t('Formule')}</th>
                <th>{t('État')}</th>
                <th className="num">{t('Crédits')}</th>
                <th className="num">{t('Pages ce mois')}</th>
                <th className="num">{t('Utilisateurs')}</th>
                <th className="num">{t('Boutiques')}</th>
                <th>{t('Accès')}</th>
                <th className="actions-col" />
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id}>
                  <td>
                    <b>{row.name}</b>
                    <div className="muted small">
                      {row.slug} · {t('depuis le {date}', { date: date(row.created_at) })}
                    </div>
                    {row.parent_name && (
                      <div className="muted small">{t('abonnement de {name}', { name: row.parent_name })}</div>
                    )}
                    {row.unverified > 0 && (
                      <div>
                        <button className="badge toggle warn" onClick={() => setRolesOf(row)}>
                          {tn(row.unverified, '{n} compte à approuver', '{n} comptes à approuver')}
                        </button>
                      </div>
                    )}
                  </td>
                  <td>
                    <select
                      value={row.plan}
                      onChange={(e) => update.mutate({ id: row.id, body: { plan: e.target.value } })}
                      disabled={update.isPending || !!row.parent_name}
                      aria-label={t('Formule de {name}', { name: row.name })}
                    >
                      {plans ? (
                        plans.map((p) => (
                          <option key={p.code} value={p.code}>
                            {planName(p)}
                          </option>
                        ))
                      ) : (
                        <option value={row.plan}>{row.plan_name}</option>
                      )}
                    </select>
                    {row.provider && <div className="muted small">{row.provider}</div>}
                  </td>
                  <td>
                    <span className={`badge ${STATUS_LABEL[row.status].tone}`}>{STATUS_LABEL[row.status].label}</span>
                  </td>
                  <td className="num"><b>{row.unlimited ? t('Illimités') : num(row.balance)}</b></td>
                  <td className="num">{num(row.used_this_month)}</td>
                  <td className="num">{row.users}</td>
                  <td className="num">{row.shops}</td>
                  <td>
                    {row.id === me?.tenant.id ? (
                      <span className="badge ok">{t('Active')}</span>
                    ) : (
                      <button
                        className={`badge toggle ${row.is_active ? 'ok' : 'off'}`}
                        onClick={() => update.mutate({ id: row.id, body: { is_active: !row.is_active } })}
                        title={row.is_active ? t('Bloquer l’accès') : t('Rétablir l’accès')}
                      >
                        {row.is_active ? t('Active') : t('Bloquée')}
                      </button>
                    )}
                  </td>
                  <td className="actions-col">
                    <div className="actions">
                      <button className="btn ghost small" onClick={() => setRolesOf(row)}>
                        <Users size={14} /> {t('Rôles')}
                      </button>
                      <button className="btn ghost small" onClick={() => setGranting(row)}>
                        <Gift size={14} /> {t('Offrir')}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {tenants.data && (
          <Pager page={tenants.data.page} pageSize={tenants.data.page_size} total={tenants.data.total} onPage={setPage} />
        )}
      </section>
    </>
  )
}

function GrantForm({ tenant, onDone }: { tenant: TenantRow; onDone: () => void }) {
  const [amount, setAmount] = useState(500)
  const [note, setNote] = useState('')
  const [days, setDays] = useState('')
  const grant = useMutation({
    mutationFn: () =>
      api(`/admin/tenants/${tenant.id}/credits`, {
        method: 'POST',
        body: JSON.stringify({ amount, note, expires_in_days: days ? Number(days) : null }),
      }),
    onSuccess: onDone,
  })

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    grant.mutate()
  }

  return (
    <form className="card form-grid" onSubmit={onSubmit}>
      <h2 className="card-title span-2">{t('Offrir des crédits à {name}', { name: tenant.name })}</h2>
      <label className="field">
        <span>{t('Nombre de crédits')}</span>
        <input type="number" min={1} required value={amount} onChange={(e) => setAmount(Number(e.target.value))} />
      </label>
      <label className="field">
        <span>{t('Valables (jours, vide = sans limite)')}</span>
        <input type="number" min={1} value={days} onChange={(e) => setDays(e.target.value)} />
      </label>
      <label className="field span-2">
        <span>{t('Motif (visible par le client)')}</span>
        <input maxLength={200} placeholder={t('Geste commercial')} value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
      {grant.isError && <div className="alert error span-2">{grant.error.message}</div>}
      <div className="span-2 actions">
        <button type="button" className="btn ghost" onClick={onDone}>
          {t('Annuler')}
        </button>
        <button className="btn primary" disabled={grant.isPending}>
          {grant.isPending ? t('Envoi…') : t('Offrir')}
        </button>
      </div>
    </form>
  )
}

const ROLES: Role[] = ['owner', 'admin', 'agent', 'viewer']

/** Rôles des membres d'une organisation : seul l'administrateur de la plateforme nomme les administrateurs. */
function TenantMembers({ tenant, onClose }: { tenant: TenantRow; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | null>(null)
  const url = `/admin/tenants/${tenant.id}/members`
  const members = useQuery({ queryKey: ['admin', 'members', tenant.id], queryFn: () => api<Member[]>(url) })
  const setRole = useMutation({
    mutationFn: ({ userId, role }: { userId: string; role: Role }) =>
      api<Member>(`${url}/${userId}`, { method: 'PATCH', body: JSON.stringify({ role }) }),
    onSuccess: () => {
      setError(null)
      void queryClient.invalidateQueries({ queryKey: ['admin', 'members', tenant.id] })
      void queryClient.invalidateQueries({ queryKey: ['members'] })
    },
    onError: (e) => setError(e.message),
  })
  const approve = useMutation({
    mutationFn: (userId: string) => api<Member>(`${url}/${userId}/verify-email`, { method: 'POST' }),
    onSuccess: () => {
      setError(null)
      void queryClient.invalidateQueries({ queryKey: ['admin'] })
      void queryClient.invalidateQueries({ queryKey: ['members'] })
    },
    onError: (e) => setError(e.message),
  })

  return (
    <section className="card table-card">
      <div className="card-head pad">
        <div>
          <h2 className="card-title">{t('Rôles')} · {tenant.name}</h2>
          <p className="muted small">
            {t('Vous seul attribuez les rôles Administrateur et Propriétaire ; l’organisation gère ses agents.')}
          </p>
        </div>
        <button className="icon-btn" onClick={onClose} aria-label={t('Fermer')}>
          <X size={18} />
        </button>
      </div>
      {error && <p className="alert error">{error}</p>}
      {members.isPending ? (
        <Loader />
      ) : members.isError ? (
        <p className="alert error">{members.error.message}</p>
      ) : (
        <table className="table">
          <thead>
            <tr>
              <th>{t('Nom')}</th>
              <th>{t('E-mail')}</th>
              <th>{t('Rôle')}</th>
              <th>{t('Statut')}</th>
            </tr>
          </thead>
          <tbody>
            {members.data.map((m) => (
              <tr key={m.user_id}>
                <td>{m.full_name || '—'}</td>
                <td>{m.email}</td>
                <td>
                  <select
                    value={m.role}
                    disabled={setRole.isPending}
                    onChange={(e) => setRole.mutate({ userId: m.user_id, role: e.target.value as Role })}
                    aria-label={t('Rôle de {name}', { name: m.email })}
                  >
                    {ROLES.map((r) => (
                      <option key={r} value={r}>
                        {roleLabel(r)}
                      </option>
                    ))}
                  </select>
                </td>
                <td>
                  <span className={`badge ${m.is_active ? 'ok' : 'off'}`}>{m.is_active ? t('Actif') : t('Désactivé')}</span>
                  {!m.email_verified && (
                    <>
                      <span className="badge warn">{t('E-mail non confirmé')}</span>
                      <button
                        className="btn ghost small"
                        disabled={approve.isPending}
                        onClick={() => approve.mutate(m.user_id)}
                        title={t('Approuver le compte de {name} sans attendre la confirmation de son e-mail', {
                          name: m.email,
                        })}
                      >
                        <MailCheck size={14} /> {t('Approuver')}
                      </button>
                    </>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  )
}
