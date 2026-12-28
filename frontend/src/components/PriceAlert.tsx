import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Check, TrendingDown, TrendingUp, X } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { date, num, t } from '../i18n'
import { api } from '../lib/api'
import type { PriceAlert as Alert } from '../lib/billing'
import { money } from '../lib/billing'

/**
 * Bandeau latéral de l'administrateur : OpenAI a changé un prix depuis la dernière fois qu'il l'a vu.
 * Il se replie en onglet sur le côté, pour ne pas cacher la page, et reste jusqu'à « J'ai vu ».
 */
export default function PriceAlert() {
  const queryClient = useQueryClient()
  const [folded, setFolded] = useState(false)
  const key = ['admin', 'price-alert']
  const alert = useQuery({
    queryKey: key,
    queryFn: () => api<Alert>('/admin/price-alert'),
    staleTime: 10 * 60_000,
    refetchInterval: 60 * 60_000,
  })
  const seen = useMutation({
    mutationFn: (at: string) => api<void>('/admin/price-alert/seen', { method: 'POST', body: JSON.stringify({ at }) }),
    onSuccess: () => queryClient.setQueryData<Alert>(key, { at: null, models: [] }),
  })
  const data = alert.data
  if (!data?.at) return null
  const at = data.at
  const fold = () => setFolded(true)
  if (folded)
    return (
      <button type="button" className="price-alert-tab" onClick={() => setFolded(false)}>
        <TrendingUp size={15} aria-hidden /> {t('Prix OpenAI modifiés')}
      </button>
    )
  return (
    <aside className="price-alert" role="status" aria-label={t('Changement de prix OpenAI')}>
      <button
        type="button"
        className="icon-btn price-alert-fold"
        onClick={fold}
        aria-label={t('Replier')}
        title={t('Replier')}
      >
        <X size={17} />
      </button>
      <p className="eyebrow">{t('Tarifs du fournisseur')}</p>
      <h2>{t('OpenAI a changé ses prix')}</h2>
      <p className="muted small">
        {t('Relevé le {date}. Coût de l’IA par crédit :', { date: date(at) })}
      </p>
      <ul>
        {data.models.map((m) => {
          const change = m.cost_before > 0 ? (m.cost_after / m.cost_before - 1) * 100 : 0
          const up = change > 0
          return (
            <li key={m.id}>
              <span>
                {m.id} {m.in_use && <span className="badge ok">{t('Utilisé')}</span>}
                <small>
                  {money(m.cost_before, 'EUR', 4)} → {money(m.cost_after, 'EUR', 4)}
                </small>
              </span>
              <b className={up ? 'up' : 'down'}>
                {up ? <TrendingUp size={15} aria-hidden /> : <TrendingDown size={15} aria-hidden />}
                {up ? '+' : ''}
                {num(Math.round(change))} %
              </b>
            </li>
          )
        })}
      </ul>
      <p className="muted small">
        {!data.models.some((m) => m.in_use) && t('Le modèle utilisé n’est pas concerné.')}{' '}
        {t('Le prix de vos abonnements n’a pas changé.')}
      </p>
      {seen.isError && <p className="warn-text small">{seen.error.message}</p>}
      <div className="price-alert-actions">
        <button type="button" className="btn ghost small" disabled={seen.isPending} onClick={() => seen.mutate(at)}>
          <Check size={14} /> {t('J’ai vu')}
        </button>
        <Link className="btn ghost small" to="/plateforme?onglet=reglages" onClick={fold}>
          {t('Voir les prix')}
        </Link>
        <Link className="btn primary small" to="/plateforme?onglet=abonnements" onClick={fold}>
          {t('Ajuster les abonnements')}
        </Link>
      </div>
    </aside>
  )
}
