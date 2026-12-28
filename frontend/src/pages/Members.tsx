import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { UserPlus } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useAuth } from '../auth/AuthContext'
import { SearchBox } from '../components/ListTools'
import { dateTime, num, t } from '../i18n'
import { api, roleLabel, ROLE_LEVEL } from '../lib/api'
import type { Member, Role } from '../lib/api'
import { membersQuery, shopsQuery } from '../lib/queries'
import type { Shop } from '../lib/shops'
import Loader from '../components/Loader'

const ROLES: Role[] = ['owner', 'admin', 'agent', 'viewer']

const formatDate = dateTime

export default function Members() {
  const { me, can } = useAuth()
  const queryClient = useQueryClient()
  const isAdmin = can('admin')
  const [showForm, setShowForm] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const members = useQuery(membersQuery)
  const shops = useQuery(shopsQuery)
  const [accessFor, setAccessFor] = useState<Member | null>(null)

  const update = useMutation({
    mutationFn: ({
      id,
      body,
    }: {
      id: string
      body: Partial<Pick<Member, 'role' | 'is_active' | 'all_shops' | 'shop_ids'>>
    }) =>
      api<Member>(`/members/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
    onSuccess: () => {
      setAccessFor(null)
      void queryClient.invalidateQueries({ queryKey: ['members'] })
    },
    onError: (e) => setError(e.message),
  })
  const shopNames = new Map((shops.data ?? []).map((s) => [s.id, s.name]))

  // Les rôles Administrateur et Propriétaire ne sont attribués que par l'administrateur de la plateforme
  // (une rétrogradation reste possible). Même règle que le serveur.
  const superadmin = !!me?.user.is_superadmin
  const rolesFor = (current?: Role) =>
    ROLES.filter(
      (r) =>
        !!me &&
        (superadmin || ROLE_LEVEL[r] <= ROLE_LEVEL[me.role]) &&
        (superadmin || ROLE_LEVEL[r] < ROLE_LEVEL.admin || (!!current && ROLE_LEVEL[r] <= ROLE_LEVEL[current])),
    )

  return (
    <div className="page">
      <header className="page-header row">
        <div>
          <p className="eyebrow">{me?.tenant.name}</p>
          <h1>{t('Utilisateurs')}</h1>
          {isAdmin && !superadmin && (
            <p className="lead">{t('Les rôles Administrateur et Propriétaire sont attribués par l’équipe SAH-IA.')}</p>
          )}
        </div>
        {isAdmin && (
          <button className="btn primary" onClick={() => {
              setNotice(null)
              setShowForm((v) => !v)
            }}>
            <UserPlus size={16} /> {t('Ajouter')}
          </button>
        )}
      </header>

      {showForm && me && (
        <NewMemberForm
          roles={rolesFor()}
          tenant={me.tenant}
          shops={shops.data ?? []}
          onCancel={() => setShowForm(false)}
          onDone={(message) => {
            setShowForm(false)
            setNotice(message)
            void queryClient.invalidateQueries({ queryKey: ['members'] })
          }}
        />
      )}

      {notice && <div className="alert success">{notice}</div>}

      {accessFor && (
        <section className="card stack">
          <h2 className="card-title">
            {t('Boutiques visibles par {name}', { name: accessFor.full_name || accessFor.email })}
          </h2>
          <ShopAccess
            shops={shops.data ?? []}
            initial={{ all_shops: accessFor.all_shops, shop_ids: accessFor.shop_ids }}
            busy={update.isPending}
            onCancel={() => setAccessFor(null)}
            onSave={(v) => update.mutate({ id: accessFor.user_id, body: v })}
          />
        </section>
      )}

      {error && (
        <div className="alert error" role="alert" onClick={() => setError(null)}>
          {error}
        </div>
      )}

      <section className="card table-card">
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
                <th>{t('Boutiques')}</th>
                <th>{t('Dernière connexion')}</th>
                <th>{t('Statut')}</th>
              </tr>
            </thead>
            <tbody>
              {members.data.map((m) => {
                const self = m.user_id === me?.user.id
                const editable = isAdmin && !self && me && ROLE_LEVEL[m.role] <= ROLE_LEVEL[me.role]
                return (
                  <tr key={m.user_id}>
                    <td>
                      {m.full_name || '—'} {self && <span className="badge soft">{t('vous')}</span>}
                    </td>
                    <td>{m.email}</td>
                    <td>
                      {editable ? (
                        <select
                          value={m.role}
                          onChange={(e) =>
                            update.mutate({ id: m.user_id, body: { role: e.target.value as Role } })
                          }
                        >
                          {rolesFor(m.role).map((r) => (
                            <option key={r} value={r}>
                              {roleLabel(r)}
                            </option>
                          ))}
                        </select>
                      ) : (
                        roleLabel(m.role)
                      )}
                    </td>
                    <td className="small">
                      {ROLE_LEVEL[m.role] >= ROLE_LEVEL.admin || m.all_shops ? (
                        t('Toutes')
                      ) : m.shop_ids.length === 0 ? (
                        <span className="warn-text">{t('Aucune')}</span>
                      ) : (
                        m.shop_ids.map((id) => shopNames.get(id) ?? '?').join(', ')
                      )}
                      {editable && ROLE_LEVEL[m.role] < ROLE_LEVEL.admin && (
                        <button className="link-btn block" onClick={() => setAccessFor(m)}>
                          {t('Modifier')}
                        </button>
                      )}
                    </td>
                    <td>{formatDate(m.last_login_at)}</td>
                    <td>
                      {editable ? (
                        <button
                          className={`badge toggle ${m.is_active ? 'ok' : 'off'}`}
                          onClick={() => update.mutate({ id: m.user_id, body: { is_active: !m.is_active } })}
                          title={m.is_active ? t('Désactiver') : t('Réactiver')}
                        >
                          {m.is_active ? t('Actif') : t('Désactivé')}
                        </button>
                      ) : (
                        <span className={`badge ${m.is_active ? 'ok' : 'off'}`}>
                          {m.is_active ? t('Actif') : t('Désactivé')}
                        </span>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </section>
    </div>
  )
}

/** Choix des boutiques visibles : toutes, ou une sélection (agents et lecture seule). */
function ShopAccess({
  shops,
  initial,
  busy,
  onSave,
  onCancel,
}: {
  shops: Shop[]
  initial: { all_shops: boolean; shop_ids: string[] }
  busy: boolean
  onSave: (v: { all_shops: boolean; shop_ids: string[] }) => void
  onCancel: () => void
}) {
  const [value, setValue] = useState(initial)
  return (
    <>
      <AccessFields shops={shops} value={value} onChange={setValue} />
      <div className="actions">
        <button type="button" className="btn ghost" onClick={onCancel}>
          {t('Annuler')}
        </button>
        <button className="btn primary" disabled={busy} onClick={() => onSave(value)}>
          {t('Enregistrer')}
        </button>
      </div>
    </>
  )
}

function AccessFields({
  shops,
  value,
  onChange,
}: {
  shops: Pick<Shop, 'id' | 'name'>[]
  value: { all_shops: boolean; shop_ids: string[] }
  onChange: (v: { all_shops: boolean; shop_ids: string[] }) => void
}) {
  return (
    <div className="radio-list">
      <label className="radio-item">
        <input type="radio" checked={value.all_shops} onChange={() => onChange({ ...value, all_shops: true })} />
        <span>{t('Toutes les boutiques')}</span>
      </label>
      <label className="radio-item">
        <input type="radio" checked={!value.all_shops} onChange={() => onChange({ ...value, all_shops: false })} />
        <span>{t('Seulement certaines boutiques (imports et commandes de ces boutiques uniquement)')}</span>
      </label>
      {!value.all_shops && (
        <div className="shop-checks">
          {shops.length === 0 && <span className="muted small">{t('Aucune boutique enregistrée.')}</span>}
          {shops.map((s) => (
            <label key={s.id} className="check-line">
              <input
                type="checkbox"
                checked={value.shop_ids.includes(s.id)}
                onChange={(e) =>
                  onChange({
                    ...value,
                    shop_ids: e.target.checked
                      ? [...value.shop_ids, s.id]
                      : value.shop_ids.filter((id) => id !== s.id),
                  })
                }
              />
              <span>{s.name}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  )
}

/** Organisation proposée, avec ses boutiques. */
interface TenantChoice {
  id: string
  name: string
  shops: Pick<Shop, 'id' | 'name'>[]
}

/** Choix des organisations visibles : celle où l'on se trouve, ou une sélection. */
function TenantFields({
  current,
  value,
  onChange,
}: {
  current: TenantChoice
  value: TenantChoice[]
  onChange: (v: TenantChoice[]) => void
}) {
  const [several, setSeveral] = useState(false)
  const [q, setQ] = useState('')
  const choices = useQuery({
    queryKey: ['members', 'organisations', q],
    queryFn: () => api<{ items: TenantChoice[]; total: number }>(`/members/organisations?${new URLSearchParams({ q })}`),
    placeholderData: keepPreviousData,
  })
  const items = choices.data?.items ?? []
  const total = choices.data?.total ?? 0
  // Une seule organisation possible : rien à choisir.
  if (!several && !q && total <= 1) return null

  // Une organisation cochée reste visible même si la recherche ne la montre plus.
  const shown = [...value.filter((v) => !items.some((i) => i.id === v.id)), ...items]
  return (
    <div className="span-2">
      <span className="field-label">{t('Organisations visibles')}</span>
      <div className="radio-list">
        <label className="radio-item">
          <input
            type="radio"
            checked={!several}
            onChange={() => {
              setSeveral(false)
              setQ('')
              onChange([current])
            }}
          />
          <span>{t('Seulement {name}', { name: current.name })}</span>
        </label>
        <label className="radio-item">
          <input type="radio" checked={several} onChange={() => setSeveral(true)} />
          <span>{t('Choisir les organisations (seules celles cochées seront visibles)')}</span>
        </label>
      </div>
      {several && (
        <div className="tenant-choice">
          {(q || total > 8) && <SearchBox value={q} placeholder={t('Rechercher une organisation')} onChange={setQ} />}
          <div className="shop-checks">
            {shown.map((item) => (
              <label key={item.id} className="check-line">
                <input
                  type="checkbox"
                  checked={value.some((v) => v.id === item.id)}
                  onChange={(e) =>
                    onChange(e.target.checked ? [...value, item] : value.filter((v) => v.id !== item.id))
                  }
                />
                <span>{item.name}</span>
              </label>
            ))}
            {items.length === 0 && !choices.isPending && <span className="muted small">{t('Aucune organisation trouvée.')}</span>}
          </div>
          {total > items.length && (
            <p className="muted small">{t('{n} organisations au total : utilisez la recherche.', { n: num(total) })}</p>
          )}
        </div>
      )}
    </div>
  )
}

function NewMemberForm({
  roles,
  tenant,
  shops,
  onCancel,
  onDone,
}: {
  roles: Role[]
  tenant: { id: string; name: string }
  shops: Shop[]
  onCancel: () => void
  onDone: (message: string) => void
}) {
  const current: TenantChoice = { id: tenant.id, name: tenant.name, shops }
  const [form, setForm] = useState({ email: '', full_name: '', role: 'agent' as Role, password: '' })
  const [chosen, setChosen] = useState<TenantChoice[] | null>(null)
  const [access, setAccess] = useState({ all_shops: true, shop_ids: [] as string[] })
  const [error, setError] = useState<string | null>(null)
  const tenants = chosen ?? [current]
  // Avec plusieurs organisations, le nom de chacune évite de confondre leurs boutiques.
  const choices = tenants.flatMap((o) =>
    o.shops.map((s) => ({ id: s.id, name: tenants.length > 1 ? `${o.name} · ${s.name}` : s.name })),
  )
  const create = useMutation({
    mutationFn: () =>
      api<Member & { existing: boolean }>('/members', {
        method: 'POST',
        body: JSON.stringify({
          ...form,
          all_shops: access.all_shops,
          // Boutique d'une organisation décochée entre-temps : retirée.
          shop_ids: access.shop_ids.filter((id) => choices.some((s) => s.id === id)),
          tenant_ids: tenants.map((o) => o.id),
        }),
      }),
    onSuccess: (m) => {
      const names = tenants.map((o) => o.name).join(', ')
      onDone(
        m.existing
          ? t('{email} avait déjà un compte : il est ajouté à {names} et garde son mot de passe.', { email: m.email, names })
          : t('{email} peut se connecter et voit : {names}.', { email: m.email, names }),
      )
    },
    onError: (e) => setError(e.message),
  })

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    if (tenants.length === 0) {
      setError(t('Cochez au moins une organisation.'))
      return
    }
    setError(null)
    create.mutate()
  }

  return (
    <form className="card form-grid" onSubmit={onSubmit}>
      <label className="field">
        <span>{t('Nom complet')}</span>
        <input value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />
      </label>
      <label className="field">
        <span>{t('E-mail')}</span>
        <input
          type="email"
          required
          value={form.email}
          onChange={(e) => setForm({ ...form, email: e.target.value })}
        />
      </label>
      <label className="field">
        <span>{t('Rôle')}</span>
        <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
          {roles.map((r) => (
            <option key={r} value={r}>
              {roleLabel(r)}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        <span>{t('Mot de passe initial (10 caractères min.)')}</span>
        <input
          type="password"
          autoComplete="new-password"
          minLength={10}
          required
          value={form.password}
          onChange={(e) => setForm({ ...form, password: e.target.value })}
        />
      </label>
      <TenantFields current={current} value={tenants} onChange={setChosen} />
      {ROLE_LEVEL[form.role] < ROLE_LEVEL.admin && (
        <div className="span-2">
          <span className="field-label">{t('Boutiques visibles')}</span>
          <AccessFields shops={choices} value={access} onChange={setAccess} />
        </div>
      )}
      {error && <div className="alert error span-2">{error}</div>}
      <div className="span-2 actions">
        <button type="button" className="btn ghost" onClick={onCancel}>
          {t('Annuler')}
        </button>
        <button className="btn primary" disabled={create.isPending}>
          {create.isPending ? t('Création…') : t('Créer l’utilisateur')}
        </button>
      </div>
    </form>
  )
}
