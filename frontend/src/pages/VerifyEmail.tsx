import { CheckCircle2, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { LangSwitch, t } from '../i18n'
import { api } from '../lib/api'
import { DEV_VERIFY_KEY } from './Signup'

/** Page ouverte depuis le lien reçu par e-mail. */
export default function VerifyEmail() {
  const [params] = useSearchParams()
  const { isAuthenticated, refreshMe } = useAuth()
  const [state, setState] = useState<'pending' | 'ok' | 'error'>('pending')
  const [message, setMessage] = useState('')
  const started = useRef(false)

  useEffect(() => {
    if (started.current) return
    started.current = true
    const token = params.get('token') ?? ''
    api<void>('/auth/verify-email', { method: 'POST', body: JSON.stringify({ token }) })
      .then(async () => {
        sessionStorage.removeItem(DEV_VERIFY_KEY)
        setState('ok')
        if (isAuthenticated) await refreshMe()
      })
      .catch((e: Error) => {
        setMessage(e.message)
        setState('error')
      })
  }, [params, isAuthenticated, refreshMe])

  return (
    <div className="login-page">
      <section className="login-hero">
        <img src="/brand/logo-group.svg" alt="Sahaza Group" className="login-logo" />
        <p className="eyebrow">{t('Confirmation')}</p>
        <h1>
          {t('Votre adresse')} <em>{t('e-mail.')}</em>
        </h1>
      </section>
      <section className="login-panel">
        <LangSwitch className="login-lang" />
        <div className="card login-card">
          {state === 'pending' && <p className="muted">{t('Vérification du lien…')}</p>}
          {state === 'ok' && (
            <>
              <CheckCircle2 size={32} color="var(--ok, #2e7d32)" />
              <h2>{t('Adresse confirmée')}</h2>
              <p className="muted">{t('Vous pouvez maintenant déposer vos bons de retour.')}</p>
              <Link className="btn primary block" to={isAuthenticated ? '/imports' : '/connexion'}>
                {isAuthenticated ? t('Déposer un bon') : t('Se connecter')}
              </Link>
            </>
          )}
          {state === 'error' && (
            <>
              <XCircle size={32} color="var(--danger, #c62828)" />
              <h2>{t('Lien non valable')}</h2>
              <p className="alert error">{message}</p>
              <p className="muted small">
                {t('Connectez-vous : un bandeau permet de recevoir un nouveau lien.')}
              </p>
              <Link className="btn ghost block" to="/">
                {t('Retour à l’application')}
              </Link>
            </>
          )}
        </div>
      </section>
    </div>
  )
}
