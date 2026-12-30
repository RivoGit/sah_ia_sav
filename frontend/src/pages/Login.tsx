import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { t } from '../i18n'
import AuthLayout, { PasswordInput } from '../components/AuthLayout'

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
    <AuthLayout
      headline={`${t('Vos remboursements,')} ${t('traités avec précision.')}`}
      lead={t(
        'SAH-IA lit vos bons de retour, classe chaque commande en remboursement total ou partiel et met à jour votre boutique après validation.',
      )}
    >
      <form className="auth-form" onSubmit={onSubmit}>
        <h1>{t('Connexion')}</h1>
        <p className="auth-intro">{t('SAH-IA SAV Remboursement')}</p>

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
          <PasswordInput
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
        <p className="auth-switch">
          {t('Pas encore de compte ?')} <Link to="/inscription">{t('Essai gratuit')}</Link>
        </p>
      </form>
    </AuthLayout>
  )
}
