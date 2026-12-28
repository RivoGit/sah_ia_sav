import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { LangSwitch, t } from '../i18n'
import { SlipArt } from '../components/Motion'

export default function Login() {
  const { login, isAuthenticated } = useAuth()
  const navigate = useNavigate()
  const location = useLocation()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const from = (location.state as { from?: { pathname: string } } | null)?.from?.pathname ?? '/'
  if (isAuthenticated) return <Navigate to={from} replace />

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await login(email, password)
      navigate(from, { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : t('Connexion impossible'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-page">
      <section className="login-hero">
        <Link to="/accueil" aria-label={t('Page d’accueil')}>
          <img src="/brand/logo-group.svg" alt="Sahaza Group" className="login-logo" />
        </Link>
        <p className="eyebrow">{t('Service après-vente')}</p>
        <h1>
          {t('Vos remboursements,')} <em>{t('traités avec précision.')}</em>
        </h1>
        <p className="lead">
          {t(
            'SAH-IA lit vos bons de retour, classe chaque commande en remboursement total ou partiel et met à jour votre boutique après validation.',
          )}
        </p>
        <SlipArt />
      </section>

      <section className="login-panel">
        <LangSwitch className="login-lang" />
        <form className="card login-card" onSubmit={onSubmit}>
          <h2>{t('Connexion')}</h2>
          <p className="muted">{t('SAH-IA SAV Remboursement')}</p>

          <label className="field">
            <span>{t('E-mail')}</span>
            <input
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </label>
          <label className="field">
            <span>{t('Mot de passe')}</span>
            <input
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </label>

          {error && (
            <div className="alert error" role="alert">
              {error}
            </div>
          )}

          <button className="btn primary block" disabled={busy}>
            {busy ? t('Connexion…') : t('Se connecter')}
          </button>
          <p className="muted small center">
            {t('Pas encore de compte ?')} <Link to="/inscription">{t('Essai gratuit')}</Link>
          </p>
        </form>
      </section>
    </div>
  )
}
