import { useMutation, useQuery } from '@tanstack/react-query'
import { Trash2, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { useAuth } from '../auth/AuthContext'
import { t, tn } from '../i18n'
import { api } from '../lib/api'
import Loader from '../components/Loader'

interface Closing {
  name: string
  imports: number
  shops: number
  disabled_accounts: number
  paid: boolean
}

interface Preview {
  blockers: string[]
  closing: Closing[]
  leaving: string[]
}

export default function DeleteAccount() {
  const [open, setOpen] = useState(false)
  return (
    <section className="card danger-card">
      <div className="card-head">
        <div>
          <h2 className="card-title">{t('Supprimer mon compte')}</h2>
          <p className="muted small">
            {t('Efface définitivement votre accès et vos informations. Vous verrez ce qui sera supprimé avant de confirmer.')}
          </p>
        </div>
        <button className="btn ghost danger" onClick={() => setOpen(true)}>
          <Trash2 size={15} /> {t('Supprimer mon compte')}
        </button>
      </div>
      {open && <DeleteDialog onClose={() => setOpen(false)} />}
    </section>
  )
}

function DeleteDialog({ onClose }: { onClose: () => void }) {
  const { me, logout } = useAuth()
  const [password, setPassword] = useState('')
  // Toujours redemandé : un bon ou un collègue a pu arriver depuis la dernière ouverture.
  const preview = useQuery({
    queryKey: ['account-deletion'],
    queryFn: () => api<Preview>('/auth/account-deletion'),
    gcTime: 0,
  })
  const remove = useMutation({
    mutationFn: () => api<void>('/auth/delete-account', { method: 'POST', body: JSON.stringify({ password }) }),
    onSuccess: () => logout(),
  })

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && !remove.isPending) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, remove.isPending])

  const plan = preview.data
  const allowed = !!plan && plan.blockers.length === 0

  return (
    <div className="viewer-backdrop" onClick={() => !remove.isPending && onClose()}>
      <form
        className="dialog narrow"
        role="dialog"
        aria-modal="true"
        aria-label={t('Supprimer mon compte')}
        onClick={(e) => e.stopPropagation()}
        onSubmit={(e: FormEvent) => {
          e.preventDefault()
          if (allowed) remove.mutate()
        }}
      >
        <header className="viewer-head">
          <strong>{t('Supprimer mon compte')}</strong>
          <span className="grow" />
          <button type="button" className="icon-btn" onClick={onClose} disabled={remove.isPending} aria-label={t('Fermer')}>
            <X size={18} />
          </button>
        </header>

        <div className="dialog-body">
          {preview.isPending && <Loader />}
          {preview.isError && <div className="alert error">{preview.error.message}</div>}
          {plan?.blockers.map((text) => (
            <div key={text} className="alert error">
              {text}
            </div>
          ))}

          {allowed && (
            <>
              <p>{t('Le compte {email} sera supprimé. C’est définitif : rien ne pourra être récupéré.', { email: me?.user.email ?? '' })}</p>
              {plan.closing.map((c) => (
                <div key={c.name} className="alert error">
                  <b>{t('L’organisation « {name} » sera supprimée aussi, car vous êtes la seule personne à l’utiliser.', { name: c.name })}</b>
                  <ul className="deletion-list">
                    <li>
                      {tn(c.imports, '{n} bon importé', '{n} bons importés')}, {tn(c.shops, '{n} boutique reliée', '{n} boutiques reliées')}
                    </li>
                    <li>{t('L’historique et les crédits restants')}</li>
                    {c.disabled_accounts > 0 && (
                      <li>{tn(c.disabled_accounts, '{n} compte désactivé', '{n} comptes désactivés')}</li>
                    )}
                    {c.paid && <li>{t('L’abonnement, arrêté tout de suite')}</li>}
                  </ul>
                  {t('Vos commandes dans la boutique ne changent pas.')}
                </div>
              ))}
              {plan.leaving.length > 0 && (
                <p className="muted">
                  {t('Vous quitterez : {names}. Le travail que vous y avez fait est conservé, sans votre nom.', {
                    names: plan.leaving.join(', '),
                  })}
                </p>
              )}
              <label className="field">
                <span>{t('Votre mot de passe, pour confirmer')}</span>
                <input
                  type="password"
                  autoComplete="current-password"
                  required
                  autoFocus
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                />
              </label>
            </>
          )}
          {remove.isError && <div className="alert error">{remove.error.message}</div>}
        </div>

        <footer className="dialog-foot">
          <button type="button" className="btn ghost" onClick={onClose} disabled={remove.isPending}>
            {allowed ? t('Annuler') : t('Fermer')}
          </button>
          {allowed && (
            <button className="btn primary" disabled={!password || remove.isPending}>
              <Trash2 size={15} /> {remove.isPending ? t('Suppression…') : t('Supprimer définitivement')}
            </button>
          )}
        </footer>
      </form>
    </div>
  )
}
