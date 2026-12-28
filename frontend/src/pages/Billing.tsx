import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CalendarClock, Check, CreditCard, ExternalLink, FlaskConical, PackagePlus } from 'lucide-react'
import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { dateTime, num, t, tn } from '../i18n'
import { api } from '../lib/api'
import { euros, formatDate, limit, organisationsFact, SOURCE_LABEL, STATUS_LABEL, useBilling } from '../lib/billing'
import type { Billing as BillingData, CheckoutResult, Plan, PlanCode } from '../lib/billing'
import { movementsQuery } from '../lib/queries'
import { CountUp } from '../components/Motion'

export default function Billing() {
  const { me, can } = useAuth()
  const queryClient = useQueryClient()
  const [params, setParams] = useSearchParams()
  const [notice, setNotice] = useState<string | null>(
    params.get('paiement') === 'ok'
      ? t('Paiement reçu : vos crédits apparaissent dès la confirmation du prestataire (quelques secondes).')
      : params.get('paiement') === 'annule'
        ? t('Paiement annulé : rien n’a été débité.')
        : null,
  )
  const [error, setError] = useState<string | null>(null)
  const [quantity, setQuantity] = useState(1)
  const billing = useBilling()
  const movements = useQuery({
    ...movementsQuery,
    enabled: can('admin'),
  })

  const refresh = (data?: BillingData) => {
    if (data) queryClient.setQueryData(['billing'], data)
    void queryClient.invalidateQueries({ queryKey: ['billing'] })
  }

  const checkout = useMutation({
    mutationFn: (body: { kind: 'plan' | 'pack'; plan?: PlanCode; quantity?: number }) =>
      api<CheckoutResult>('/billing/checkout', { method: 'POST', body: JSON.stringify(body) }),
    onSuccess: (r) => {
      if (r.url) window.location.assign(r.url)
      else {
        setNotice(r.message)
        refresh()
      }
    },
    onError: (e) => setError(e.message),
  })
  const portal = useMutation({
    mutationFn: () => api<{ url: string }>('/billing/portal', { method: 'POST' }),
    onSuccess: (r) => window.location.assign(r.url),
    onError: (e) => setError(e.message),
  })
  const cancel = useMutation({
    mutationFn: (value: boolean) =>
      api<BillingData>('/billing/cancel', { method: 'POST', body: JSON.stringify({ cancel: value }) }),
    onSuccess: refresh,
    onError: (e) => setError(e.message),
  })
  const renew = useMutation({
    mutationFn: () => api<BillingData>('/billing/simulated/renew', { method: 'POST' }),
    onSuccess: (data) => {
      setNotice(t('Mois suivant simulé.'))
      refresh(data)
    },
    onError: (e) => setError(e.message),
  })

  if (billing.isPending) return <div className="page"><p className="muted wait">{t('Chargement…')}</p></div>
  if (billing.isError) return <div className="page"><p className="alert error">{billing.error.message}</p></div>
  const b = billing.data
  const paid = b.status === 'active' || b.status === 'past_due'
  const busy = checkout.isPending || portal.isPending || cancel.isPending || renew.isPending
  const status = STATUS_LABEL[b.status]

  return (
    <div className="page">
      <header className="page-header row">
        <div>
          <p className="eyebrow">{me?.tenant.name}</p>
          <h1>{t('Abonnement et crédits')}</h1>
          <p className="lead">{t('1 crédit = 1 page de bon lue par l’IA. Une page non lue est recréditée.')}</p>
        </div>
        {b.can_manage && b.portal_available && (
          <button className="btn ghost" onClick={() => portal.mutate()} disabled={busy}>
            <ExternalLink size={16} /> {t('Factures et carte bancaire')}
          </button>
        )}
      </header>

      {notice && (
        <div className="alert info" role="status" onClick={() => { setNotice(null); setParams({}) }}>
          {notice}
        </div>
      )}
      {error && <div className="alert error" role="alert" onClick={() => setError(null)}>{error}</div>}
      {b.provider === 'simulated' && (
        <div className="alert warn row-between">
          <span>
            <FlaskConical size={15} /> {t('Mode développement : les paiements sont simulés, aucun prélèvement réel.')}
          </span>
          {b.can_manage && paid && b.subscription_provider === 'simulated' && (
            <button className="btn ghost small" onClick={() => renew.mutate()} disabled={busy}>
              <CalendarClock size={14} /> {t('Simuler le mois suivant')}
            </button>
          )}
        </div>
      )}
      {b.managed_by && (
        <div className="alert info">
          {t('Cette organisation utilise l’abonnement et les crédits de « {name} » : ils se gèrent depuis celle-ci.', {
            name: b.managed_by,
          })}
        </div>
      )}
      {b.provider === null && b.can_manage && (
        <div className="alert warn">{t('Le paiement en ligne n’est pas encore configuré sur ce serveur.')}</div>
      )}
      {b.status === 'past_due' && (
        <div className="alert error">
          {t('Le dernier paiement a échoué : mettez à jour votre carte pour garder vos crédits mensuels.')}
        </div>
      )}

      <section className="kpi-grid">
        <div className="card kpi">
          <span className="kpi-label">{t('Crédits disponibles')}</span>
          <span className="kpi-value">
            {b.unlimited ? t('Illimités') : <CountUp value={b.balance} />}
          </span>
          <span className="kpi-hint">{b.unlimited ? t('compte administrateur') : t('pages encore lisibles')}</span>
        </div>
        <div className="card kpi">
          <span className="kpi-label">{t('Pages lues ce mois')}</span>
          <span className="kpi-value">
            <CountUp value={b.used_this_month} />
          </span>
          <span className="kpi-hint">
            {b.pages_per_month ? t('sur {n} incluses', { n: num(b.pages_per_month) }) : t('depuis le 1er')}
          </span>
        </div>
        <div className="card kpi">
          <span className="kpi-label">{t('Formule')}</span>
          <span className="kpi-value">{b.plan.name}</span>
          <span className="kpi-hint">
            <span className={`badge ${status.tone}`}>{status.label}</span>
            {b.cancel_at_period_end && ` ${t('résiliée en fin de période')}`}
          </span>
        </div>
        <div className="card kpi">
          <span className="kpi-label">{b.cancel_at_period_end ? t('Fin de l’abonnement') : t('Prochain renouvellement')}</span>
          <span className="kpi-value small-value">{paid ? formatDate(b.current_period_end) : '—'}</span>
          <span className="kpi-hint">
            {t('Boutiques')} {b.shops_used}/{limit(b.max_shops)} · {t('Utilisateurs')} {b.users_used}/{limit(b.max_users)} ·{' '}
            {t('Organisations en plus')} {b.organisations_used}/{limit(b.max_organisations)}
          </span>
        </div>
      </section>

      <section className="plan-grid">
        {b.plans
          .filter((p) => p.code !== 'trial' || b.plan.code === 'trial')
          .map((p) => (
            <PlanCard
              key={p.code}
              plan={p}
              trialPages={b.trial_pages}
              current={p.code === b.plan.code && b.status !== 'canceled'}
              canBuy={b.can_manage && b.provider !== null}
              busy={busy}
              upgradeLabel={paid ? t('Changer pour cette formule') : t('S’abonner')}
              onChoose={() => {
                setError(null)
                checkout.mutate({ kind: 'plan', plan: p.code })
              }}
            />
          ))}
        <div className="card plan-card pack">
          <PackagePlus size={22} color="var(--brand)" />
          <h3>{t('Recharge')}</h3>
          <div className="plan-price">
            {b.pack.price_eur} € <span>{t('HT')}</span>
          </div>
          <ul className="plan-facts">
            <li>
              <Check size={14} /> {t('{n} crédits en plus', { n: b.pack.pages })}
            </li>
            <li>
              <Check size={14} /> {t('valables {n} mois', { n: Math.round(b.pack.validity_days / 30) })}
            </li>
            <li>
              <Check size={14} /> {t('utilisés après les crédits du mois')}
            </li>
          </ul>
          {b.can_manage && b.provider !== null && (
            <div className="plan-action">
              <select value={quantity} onChange={(e) => setQuantity(Number(e.target.value))} aria-label={t('Quantité')}>
                {[1, 2, 3, 4, 5, 10].map((n) => (
                  <option key={n} value={n}>
                    {t('{n} × {pages} crédits — {price} € HT', { n, pages: b.pack.pages, price: n * b.pack.price_eur })}
                  </option>
                ))}
              </select>
              <button
                className="btn primary block"
                disabled={busy}
                onClick={() => {
                  setError(null)
                  checkout.mutate({ kind: 'pack', quantity })
                }}
              >
                <CreditCard size={15} /> {t('Acheter')}
              </button>
            </div>
          )}
        </div>
      </section>

      {b.can_manage && paid && b.subscription_provider !== 'manual' && b.provider !== null && (
        <section className="card row-between">
          <div>
            <h2 className="card-title">{t('Résiliation')}</h2>
            <p className="muted small">
              {b.cancel_at_period_end
                ? t('L’abonnement s’arrêtera le {date}. Les recharges restent utilisables.', {
                    date: formatDate(b.current_period_end),
                  })
                : t('L’abonnement reste actif jusqu’à la fin de la période payée. Les recharges restent utilisables.')}
            </p>
          </div>
          <button className="btn ghost" disabled={busy} onClick={() => cancel.mutate(!b.cancel_at_period_end)}>
            {b.cancel_at_period_end ? t('Reprendre l’abonnement') : t('Résilier en fin de période')}
          </button>
        </section>
      )}

      <section className="card table-card">
        <h2 className="card-title pad">{t('Crédits attribués')}</h2>
        {b.buckets.length === 0 ? (
          <p className="muted pad">{t('Aucun crédit pour le moment.')}</p>
        ) : (
          <table className="table compact">
            <thead>
              <tr>
                <th>{t('Origine')}</th>
                <th>{t('Détail')}</th>
                <th className="num">{t('Attribués')}</th>
                <th className="num">{t('Restants')}</th>
                <th>{t('Valables jusqu’au')}</th>
              </tr>
            </thead>
            <tbody>
              {b.buckets.map((k) => {
                const expired = k.expires_at !== null && new Date(k.expires_at) < new Date()
                return (
                  <tr key={k.id} className={expired ? 'muted' : ''}>
                    <td><span className="badge soft">{SOURCE_LABEL[k.source]}</span></td>
                    <td className="small">{k.note ?? '—'}</td>
                    <td className="num">{num(k.granted)}</td>
                    <td className="num"><b>{expired ? 0 : num(k.remaining)}</b></td>
                    <td className="small">
                      {k.expires_at
                        ? expired
                          ? t('expiré le {date}', { date: formatDate(k.expires_at) })
                          : formatDate(k.expires_at)
                        : t('sans limite')}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </section>

      {can('admin') && (
        <section className="card table-card">
          <h2 className="card-title pad">{t('Historique des crédits')}</h2>
          {movements.isPending ? (
            <p className="muted pad wait">{t('Chargement…')}</p>
          ) : movements.isError ? (
            <p className="alert error">{movements.error.message}</p>
          ) : movements.data.length === 0 ? (
            <p className="muted pad">{t('Aucun mouvement.')}</p>
          ) : (
            <table className="table compact">
              <thead>
                <tr>
                  <th>{t('Date')}</th>
                  <th>{t('Mouvement')}</th>
                  <th className="num">{t('Crédits')}</th>
                  <th>{t('Détail')}</th>
                  <th>{t('Par')}</th>
                </tr>
              </thead>
              <tbody>
                {movements.data.map((m) => (
                  <tr key={m.id}>
                    <td className="small">{dateTime(m.created_at)}</td>
                    <td>{m.kind === 'grant' ? t('Attribution') : m.kind === 'debit' ? t('Page lue') : t('Page non lue, rendue')}</td>
                    <td className={`num ${m.amount > 0 ? 'ok-text' : ''}`}>{m.amount > 0 ? `+${m.amount}` : m.amount}</td>
                    <td className="small">
                      {m.import_id ? (
                        <Link to={`/imports/${m.import_id}`}>
                          {m.import_filename ?? t('Import')} · {t('p. {n}', { n: m.page_number ?? '' })}
                        </Link>
                      ) : (
                        m.note ?? '—'
                      )}
                      {m.import_id && m.kind === 'refund' && m.note && <div className="muted">{m.note}</div>}
                    </td>
                    <td className="small">{m.user_name ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
    </div>
  )
}

function PlanCard({
  plan, trialPages, current, canBuy, busy, upgradeLabel, onChoose,
}: {
  plan: Plan
  trialPages: number
  current: boolean
  canBuy: boolean
  busy: boolean
  upgradeLabel: string
  onChoose: () => void
}) {
  return (
    <div className={`card plan-card ${current ? 'current' : ''} ${plan.featured ? 'featured' : ''}`}>
      {current && <span className="badge ok plan-flag">{t('Votre formule')}</span>}
      <h3>{plan.name}</h3>
      <div className="plan-price">
        {euros(plan.price_eur)}
        {plan.price_eur ? <span>{t('/ mois')}</span> : null}
      </div>
      <p className="muted small">{plan.description}</p>
      <ul className="plan-facts">
        <li>
          <Check size={14} />{' '}
          {plan.code === 'trial'
            ? tn(trialPages, '{n} crédit offert', '{n} crédits offerts')
            : plan.pages_per_month
              ? t('{n} crédits par mois', { n: num(plan.pages_per_month) })
              : t('volume sur mesure')}
        </li>
        <li>
          <Check size={14} />{' '}
          {plan.max_shops === null ? t('Boutiques illimitées') : tn(plan.max_shops, '{n} boutique', '{n} boutiques')}
        </li>
        <li>
          <Check size={14} />{' '}
          {plan.max_users === null ? t('Utilisateurs illimités') : tn(plan.max_users, '{n} utilisateur', '{n} utilisateurs')}
        </li>
        {organisationsFact(plan) && (
          <li>
            <Check size={14} /> {organisationsFact(plan)}
          </li>
        )}
      </ul>
      <div className="plan-action">
        {current ? (
          <button className="btn ghost block" disabled>
            {t('Formule actuelle')}
          </button>
        ) : plan.self_serve ? (
          canBuy && (
            <button className="btn primary block" disabled={busy} onClick={onChoose}>
              {upgradeLabel}
            </button>
          )
        ) : plan.code !== 'trial' ? (
          <p className="muted small">{t('Contactez l’équipe SAH-IA pour un devis.')}</p>
        ) : null}
      </div>
    </div>
  )
}
