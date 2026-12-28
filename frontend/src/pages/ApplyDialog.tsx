import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Mail, MailX, Send, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { t, tn } from '../i18n'
import { api } from '../lib/api'
import { APPLY_ACTION } from '../lib/imports'
import type { ApplyLine, ApplyResult } from '../lib/imports'

/**
 * Application dans la boutique en deux temps : un essai à blanc (lecture des
 * statuts actuels, rien n'est écrit), puis l'envoi réel après confirmation.
 */
export function ApplyDialog({ importId, onClose }: { importId: string; onClose: () => void }) {
  const queryClient = useQueryClient()
  const [result, setResult] = useState<ApplyResult | null>(null)
  const [error, setError] = useState<string | null>(null)
  const started = useRef(false)

  const run = useMutation({
    mutationFn: (dryRun: boolean) =>
      api<ApplyResult>(`/imports/${importId}/apply`, { method: 'POST', body: JSON.stringify({ dry_run: dryRun }) }),
    onSuccess: (r) => {
      setResult(r)
      queryClient.setQueryData(['import', importId], r.detail)
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
    },
    onError: (e) => setError(e.message),
  })

  useEffect(() => {
    if (started.current) return
    started.current = true
    run.mutate(true)
  }, [run])

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && !run.isPending) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, run.isPending])

  const lines = result?.results ?? []
  const count = (action: ApplyLine['action']) => lines.filter((l) => l.action === action).length
  const toChange = count('would_change')
  const done = result && !result.dry_run

  return (
    <div className="viewer-backdrop" onClick={() => !run.isPending && onClose()}>
      <div className="dialog" role="dialog" aria-label={t('Appliquer dans la boutique')} onClick={(e) => e.stopPropagation()}>
        <header className="viewer-head">
          <strong>{done ? t('Statuts mis à jour') : t('Appliquer dans la boutique')}</strong>
          <span className="grow" />
          <button className="icon-btn" onClick={onClose} disabled={run.isPending} aria-label={t('Fermer')}>
            <X size={18} />
          </button>
        </header>

        <div className="dialog-body">
          {error && <div className="alert error">{error}</div>}
          {!result && run.isPending && (
            <p className="muted">{t('Lecture des statuts actuels dans la boutique… Rien n’est encore modifié.')}</p>
          )}

          {result && (
            <>
              <p className={done ? '' : 'muted'}>
                {done ? (
                  <>
                    <b>{count('changed')}</b> {tn(count('changed'), 'commande changée', 'commandes changées')}
                    {count('already') > 0 && `, ${t('{n} déjà au bon statut', { n: count('already') })}`}
                    {count('state_changed') > 0 && `, ${t('{n} à revoir', { n: count('state_changed') })}`}
                    {count('failed') > 0 && `, ${t('{n} en échec (à relancer)', { n: count('failed') })}`}.
                  </>
                ) : (
                  <>
                    {t('Essai à blanc : rien n’a été modifié.')} <b>{toChange}</b>{' '}
                    {tn(
                      toChange,
                      'commande changera de statut si vous confirmez.',
                      'commandes changeront de statut si vous confirmez.',
                    )}
                  </>
                )}
              </p>
              <p className="small notify-line">
                {result.notify_customer ? <Mail size={14} /> : <MailX size={14} />}
                {result.notify_customer
                  ? t('Le client est prévenu par e-mail (réglage de la boutique).')
                  : t('Le client n’est pas prévenu par e-mail (réglage de la boutique).')}
              </p>
              <table className="table compact">
                <thead>
                  <tr>
                    <th>{t('Commande')}</th>
                    <th>{t('Page(s)')}</th>
                    <th>{t('Statut')}</th>
                    <th>{t('Résultat')}</th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l) => (
                    <tr key={l.position}>
                      <td>
                        <span className="mono">#{l.order_id}</span>
                        <div className="muted small mono">{l.reference}</div>
                      </td>
                      <td>{l.page_numbers.join(', ')}</td>
                      <td className="small">
                        <span className="status-move">
                          <span className="muted">{l.from_status_name ?? (l.from_status_id ? `#${l.from_status_id}` : '?')}</span>
                          <ArrowRight size={13} />
                          <b>{l.to_status_name ?? `#${l.to_status_id}`}</b>
                        </span>
                      </td>
                      <td>
                        <span className={`badge ${APPLY_ACTION[l.action].tone}`}>{APPLY_ACTION[l.action].label}</span>
                        {l.action !== 'would_change' && l.action !== 'changed' && (
                          <div className="muted small">{l.message}</div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </>
          )}
        </div>

        <footer className="dialog-foot">
          {done ? (
            <button className="btn primary" onClick={onClose}>
              {t('Fermer')}
            </button>
          ) : (
            <>
              <button className="btn ghost" onClick={onClose} disabled={run.isPending}>
                {t('Annuler')}
              </button>
              <button
                className="btn primary"
                disabled={!result || run.isPending || lines.length === 0}
                onClick={() => {
                  setError(null)
                  run.mutate(false)
                }}
              >
                <Send size={15} />{' '}
                {run.isPending && result
                  ? t('Envoi en cours…')
                  : toChange > 0
                    ? tn(toChange, 'Appliquer {n} changement', 'Appliquer {n} changements')
                    : t('Confirmer')}
              </button>
            </>
          )}
        </footer>
      </div>
    </div>
  )
}
