import { useState } from 'react'
import type { ChangeEvent, FormEvent } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { LangSwitch, t } from '../i18n'
import { SlipArt } from '../components/Motion'

export const DEV_VERIFY_KEY = 'sahia.dev-verify-url'

export default function Signup() {
  const { signup, isAuthenticated } = useAuth()
  const navigate = useNavigate()
  const [form, setForm] = useState({ company: '', full_name: '', email: '', password: '' })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  if (isAuthenticated && !busy) return <Navigate to="/" replace />

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const res = await signup(form)
      // Développement sans serveur e-mail : le lien de confirmation est gardé pour l'afficher.
      if (res.verify_url) sessionStorage.setItem(DEV_VERIFY_KEY, res.verify_url)
      navigate('/', { replace: true })
    } catch (err) {
      setError(err instanceof Error ? err.message : t('Inscription impossible'))
      setBusy(false)
    }
  }

  const set = (key: keyof typeof form) => (e: ChangeEvent<HTMLInputElement>) =>
    setForm({ ...form, [key]: e.target.value })

  return (
    <div className="login-page">
      <section className="login-hero">
        <Link to="/accueil" aria-label={t('Page d’accueil')}>
          <img src="/brand/logo-group.svg" alt="Sahaza Group" className="login-logo" />
        </Link>
        <p className="eyebrow">{t('Essai gratuit')}</p>
        <h1>
          {t('Commencez avec')} <em>{t('des crédits offerts.')}</em>
        </h1>
        <p className="lead">
          {t(
            'Créez votre espace, connectez votre boutique (PrestaShop, WooCommerce ou Shopify) et déposez vos premiers bons de retour. Sans carte bancaire.',
          )}
        </p>
        <SlipArt />
      </section>

      <section className="login-panel">
        <LangSwitch className="login-lang" />
        <form className="card login-card" onSubmit={onSubmit}>
          <h2>{t('Créer un compte')}</h2>
          <p className="muted">{t('1 crédit = 1 page de bon lue par l’IA')}</p>

          <label className="field">
            <span>{t('Société ou boutique')}</span>
            <input required minLength={2} autoComplete="organization" value={form.company} onChange={set('company')} />
          </label>
          <label className="field">
            <span>{t('Votre nom')}</span>
            <input required minLength={2} autoComplete="name" value={form.full_name} onChange={set('full_name')} />
          </label>
          <label className="field">
            <span>{t('E-mail professionnel')}</span>
            <input type="email" required autoComplete="email" value={form.email} onChange={set('email')} />
          </label>
          <label className="field">
            <span>{t('Mot de passe (10 caractères min.)')}</span>
            <input
              type="password"
              required
              minLength={10}
              autoComplete="new-password"
              value={form.password}
              onChange={set('password')}
            />
          </label>

          {error && (
            <div className="alert error" role="alert">
              {error}
            </div>
          )}

          <button className="btn primary block" disabled={busy}>
            {busy ? t('Création…') : t('Créer mon espace')}
          </button>
          <p className="muted small center">
            {t('Déjà un compte ?')} <Link to="/connexion">{t('Se connecter')}</Link>
          </p>
        </form>
      </section>
    </div>
  )
}
