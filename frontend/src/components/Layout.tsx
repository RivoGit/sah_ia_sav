import { useMutation, useQueryClient } from '@tanstack/react-query'
import {
  CreditCard,
  FileUp,
  LayoutDashboard,
  LogOut,
  MailWarning,
  Menu,
  Settings,
  ShieldCheck,
  Store,
  Users,
  X,
} from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, NavLink, Outlet } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { LangSwitch, t } from '../i18n'
import { api, roleLabel } from '../lib/api'
import { useBilling } from '../lib/billing'
import { prepareMenu, preparePage } from '../lib/queries'
import { DEV_VERIFY_KEY } from '../pages/Signup'
import { slide } from '../lib/motion'
import { CountUp } from './Motion'
import PriceAlert from './PriceAlert'

const NAV = [
  { to: '/', label: 'Tableau de bord', icon: LayoutDashboard, end: true },
  { to: '/imports', label: 'Imports de bons', icon: FileUp },
  { to: '/boutiques', label: 'Boutiques', icon: Store },
  { to: '/utilisateurs', label: 'Utilisateurs', icon: Users },
  { to: '/abonnement', label: 'Abonnement', icon: CreditCard },
  { to: '/parametres', label: 'Paramètres', icon: Settings },
]

/** Bandeau tant que l'adresse e-mail n'est pas confirmée (nécessaire pour consommer des crédits). */
function VerifyBanner() {
  const [devUrl, setDevUrl] = useState<string | null>(() => sessionStorage.getItem(DEV_VERIFY_KEY))
  const [sent, setSent] = useState(false)
  const resend = useMutation({
    mutationFn: () => api<{ sent: boolean; verify_url: string | null }>('/auth/resend-verification', { method: 'POST' }),
    onSuccess: (r) => {
      if (r.verify_url) {
        sessionStorage.setItem(DEV_VERIFY_KEY, r.verify_url)
        setDevUrl(r.verify_url)
      }
      setSent(r.sent)
    },
  })
  const devPath = devUrl ? devUrl.slice(devUrl.indexOf('/verifier-email')) : null
  return (
    <div className="alert warn verify-banner">
      <MailWarning size={16} />
      <span>
        {t('Confirmez votre adresse e-mail pour déposer des bons.')}{' '}
        {sent ? t('Un nouveau lien vient d’être envoyé.') : null}
      </span>
      {devPath ? (
        <Link className="btn primary small" to={devPath}>
          {t('Confirmer (développement)')}
        </Link>
      ) : (
        <button className="btn ghost small" onClick={() => resend.mutate()} disabled={resend.isPending}>
          {t('Renvoyer le lien')}
        </button>
      )}
    </div>
  )
}

function CreditCounter({ compact = false }: { compact?: boolean }) {
  const billing = useBilling()
  if (!billing.data) return null
  const { unlimited } = billing.data
  const low = !unlimited && billing.data.balance < billing.data.low_credit_alert
  return (
    <Link
      to="/abonnement"
      className={`credit-counter${low ? ' low' : ''}${compact ? ' compact' : ''}`}
      title={unlimited ? t('Crédits illimités') : t('Crédits disponibles (1 crédit = 1 page)')}
    >
      <span>{t('Crédits')}</span>
      <b>
        {unlimited ? <span aria-label={t('Illimités')}>∞</span> : <CountUp value={billing.data.balance} />}
      </b>
      <small>{billing.data.plan.name}</small>
    </Link>
  )
}

function initials(name: string, email: string) {
  const source = name.trim() || email
  return source
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((p) => p[0]!.toUpperCase())
    .join('')
}

export default function Layout() {
  const { me, logout, switchTenant } = useAuth()
  // Sur téléphone et tablette, le menu s'ouvre par-dessus la page.
  const [menuOpen, setMenuOpen] = useState(false)
  const close = () => setMenuOpen(false)
  const queryClient = useQueryClient()
  const account = me && `${me.user.id} ${me.tenant.id}`
  useEffect(() => {
    if (me) return prepareMenu(queryClient, me)
    // Une seule fois par compte et par organisation, pas à chaque mise à jour de « me ».
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, [queryClient, account])
  if (!me) return null
  // Souris ou clavier sur un lien : ses données sont demandées avant le clic.
  const prepare = (to: string) => {
    const ask = () => void preparePage(queryClient, me, to)
    return { onPointerEnter: ask, onFocus: ask }
  }

  return (
    <div className="shell">
      <header className="topbar">
        <button className="icon-btn" onClick={() => setMenuOpen(true)} aria-label={t('Ouvrir le menu')}>
          <Menu size={22} />
        </button>
        <Link to="/" className="topbar-brand">
          <img src="/brand/logo-group.svg" alt="Sahaza Group" />
          <span>SAH-IA</span>
        </Link>
        <LangSwitch className="compact" />
        <CreditCounter compact />
      </header>
      {menuOpen && <div className="backdrop" onClick={close} aria-hidden />}

      <aside className={`sidebar${menuOpen ? ' open' : ''}`}>
        <button className="icon-btn sidebar-close" onClick={close} aria-label={t('Fermer le menu')}>
          <X size={20} />
        </button>
        <div className="sidebar-brand">
          <img src="/brand/logo-group.svg" alt="Sahaza Group" className="brand-logo" />
          <div className="brand-product">
            SAH-IA <span>{t('SAV Remboursement')}</span>
          </div>
        </div>

        <div className="tenant-box">
          <label htmlFor="tenant">{t('Organisation')}</label>
          {me.memberships.length > 1 ? (
            <select
              id="tenant"
              value={me.tenant.id}
              onChange={(e) => {
                close()
                void switchTenant(e.target.value)
              }}
            >
              {me.memberships.map((m) => (
                <option key={m.tenant.id} value={m.tenant.id}>
                  {m.tenant.name}
                </option>
              ))}
            </select>
          ) : (
            <div id="tenant" className="tenant-name">
              {me.tenant.name}
            </div>
          )}
        </div>

        <nav className="nav" ref={slide}>
          {NAV.map(({ to, label, icon: Icon, end }) => (
            <NavLink key={to} to={to} end={end} className="nav-link" onClick={close} {...prepare(to)}>
              <Icon size={18} strokeWidth={1.8} aria-hidden />
              {t(label)}
            </NavLink>
          ))}
          {me.user.is_superadmin && (
            <NavLink to="/plateforme" className="nav-link" onClick={close} {...prepare('/plateforme')}>
              <ShieldCheck size={18} strokeWidth={1.8} aria-hidden />
              {t('Plateforme')}
            </NavLink>
          )}
        </nav>

        <CreditCounter />
        <LangSwitch className="sidebar-lang" />

        <div className="sidebar-user">
          <div className="avatar" aria-hidden>
            {initials(me.user.full_name, me.user.email)}
          </div>
          <div className="user-meta">
            <strong>{me.user.full_name || me.user.email}</strong>
            <span>{roleLabel(me.role)}</span>
          </div>
          <button className="icon-btn" onClick={logout} title={t('Se déconnecter')} aria-label={t('Se déconnecter')}>
            <LogOut size={18} />
          </button>
        </div>
      </aside>

      <main className="content">
        {!me.user.email_verified_at && <VerifyBanner />}
        <Outlet />
      </main>
      {me.user.is_superadmin && <PriceAlert />}
    </div>
  )
}
