import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { CreditCard, FlaskConical } from 'lucide-react'
import { useNavigate, useParams } from 'react-router-dom'
import { num, t } from '../i18n'
import { api } from '../lib/api'
import { useBilling } from '../lib/billing'
import type { Billing, CheckoutDetail } from '../lib/billing'
import Loader from '../components/Loader'

/** Page de paiement factice (développement) : remplace la page Stripe, aucun prélèvement réel. */
export default function SimulatedCheckout() {
  const { id } = useParams()
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const checkout = useQuery({
    queryKey: ['checkout', id],
    queryFn: () => api<CheckoutDetail>(`/billing/simulated/${id}`),
  })
  const pay = useMutation({
    mutationFn: () => api<Billing>(`/billing/simulated/${id}/complete`, { method: 'POST' }),
    onSuccess: (data) => {
      queryClient.setQueryData(['billing'], data)
      navigate('/abonnement?paiement=ok')
    },
  })
  const abandon = useMutation({
    mutationFn: () => api<void>(`/billing/simulated/${id}/cancel`, { method: 'POST' }),
    onSettled: () => navigate('/abonnement?paiement=annule'),
  })

  const c = checkout.data
  const offer = useBilling().data
  const plan = offer?.plans.find((p) => p.code === c?.plan)?.name ?? ''
  return (
    <div className="page narrow">
      <header className="page-header">
        <p className="eyebrow">
          <FlaskConical size={14} /> {t('Paiement simulé')}
        </p>
        <h1>{t('Récapitulatif')}</h1>
        <p className="lead">
          {t(
            'En production, cette étape est la page de paiement sécurisée Stripe (carte Visa / Mastercard, PayPal, SEPA…). Ici, aucun moyen de paiement n’est demandé.',
          )}
        </p>
      </header>
      {checkout.isPending && <Loader />}
      {checkout.isError && <p className="alert error">{checkout.error.message}</p>}
      {c && (
        <section className="card stack">
          <div className="row-between">
            <span>
              {c.kind === 'plan'
                ? t('Abonnement {plan} (mensuel)', { plan })
                : t('Recharge {n} × {pages} crédits', { n: c.quantity, pages: num(offer?.pack.pages ?? 0) })}
            </span>
            <b>{t('{value} € HT', { value: c.amount_eur ?? 0 })}</b>
          </div>
          {c.status !== 'open' ? (
            <div className="alert warn">
              {c.status === 'completed' ? t('Ce paiement a déjà été réglé.') : t('Ce paiement a déjà été annulé.')}
            </div>
          ) : (
            <div className="actions">
              <button className="btn ghost" disabled={pay.isPending || abandon.isPending} onClick={() => abandon.mutate()}>
                {t('Annuler')}
              </button>
              <button className="btn primary" disabled={pay.isPending} onClick={() => pay.mutate()}>
                <CreditCard size={15} /> {pay.isPending ? t('Paiement…') : t('Payer (simulation)')}
              </button>
            </div>
          )}
          {pay.isError && <p className="alert error">{pay.error.message}</p>}
        </section>
      )}
    </div>
  )
}
