import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { FormEvent } from 'react'
import { useAuth } from '../auth/AuthContext'
import { t } from '../i18n'
import { api, tokenStore } from '../lib/api'
import type { Tenant, Token } from '../lib/api'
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
      <DeleteAccount />
    </div>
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
