import { Eye, EyeOff } from 'lucide-react'
import { useState } from 'react'
import type { InputHTMLAttributes, ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { LangSwitch, t } from '../i18n'
import { PenMark } from './Motion'
import './auth.css'

/** Sign-in, sign-up and e-mail confirmation: the form on a full-height panel, the product beside it. */
export default function AuthLayout({ headline, lead, children }: { headline: ReactNode; lead: string; children: ReactNode }) {
  return (
    <div className="auth">
      <section className="auth-scene">
        <div className="auth-scene-inner">
          <HomeLogo />
          <div className="auth-pitch">
            <p className="auth-headline">{headline}</p>
            <p className="auth-lead">{lead}</p>
          </div>
          <ReturnSlip />
        </div>
      </section>
      <main className="auth-panel">
        <header className="auth-top">
          <HomeLogo />
          <LangSwitch />
        </header>
        <div className="auth-body">{children}</div>
      </main>
    </div>
  )
}

/** Rendered on the scene and on the form panel; auth.css shows one at a time, depending on the width. */
function HomeLogo() {
  return (
    <Link className="auth-logo" to="/accueil" aria-label={t('Page d’accueil')}>
      <img src="/brand/logo-group.svg" alt="Sahaza Group" />
    </Link>
  )
}

/** Illustrative example (made-up data): a hand-marked return slip and the decision drawn from it. */
function ReturnSlip() {
  const lines: [string, 'R' | 'G'][] = [
    [t('Robe fleurie'), 'R'],
    [t('Chemise en lin'), 'G'],
    [t('Baskets cuir'), 'R'],
  ]
  return (
    <div className="auth-slip" aria-hidden>
      <div className="auth-slip-sheet">
        <div className="auth-slip-head">
          <b>{t('Bon de retour')}</b>
          <span>#20481</span>
        </div>
        <ul>
          {lines.map(([name, mark], i) => (
            <li key={name}>
              {name}
              <PenMark mark={mark} delay={0.7 + i * 0.4} />
            </li>
          ))}
        </ul>
        <div className="auth-slip-result">
          <b>{t('Remboursement partiel')}</b>
          <span>{t('2 à rembourser · 1 gardé')}</span>
        </div>
      </div>
    </div>
  )
}

/** Password input with a button to show what was typed. */
export function PasswordInput(props: InputHTMLAttributes<HTMLInputElement>) {
  const [shown, setShown] = useState(false)
  const label = shown ? t('Masquer le mot de passe') : t('Afficher le mot de passe')
  return (
    <span className="auth-password">
      <input {...props} type={shown ? 'text' : 'password'} />
      <button type="button" onClick={() => setShown(!shown)} aria-label={label} title={label}>
        {shown ? <EyeOff size={19} strokeWidth={1.7} aria-hidden /> : <Eye size={19} strokeWidth={1.7} aria-hidden />}
      </button>
    </span>
  )
}
