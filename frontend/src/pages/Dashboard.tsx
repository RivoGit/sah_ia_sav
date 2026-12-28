import { Check, ClipboardCheck, FileUp, Store } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { locale, num as n, t, tn } from '../i18n'
import { formatDate, limit, useBilling } from '../lib/billing'
import { useDashboard, type Dashboard as Data } from '../lib/dashboard'
import { bonFormats, IMPORT_STATUS } from '../lib/imports'
import type { Situation } from '../lib/imports'
import { formatDateTime } from '../lib/shops'
import { CountUp, SlipArt } from '../components/Motion'
import Loader from '../components/Loader'

export default function Dashboard() {
  const { me, can } = useAuth()
  const firstName = (me?.user.full_name || '').split(' ')[0]
  const dashboard = useDashboard()
  const d = dashboard.data

  return (
    <div className="page">
      <header className="card welcome">
        <div>
          <p className="eyebrow">{me?.tenant.name}</p>
          <h1>
            {firstName ? t('Bonjour, {name}', { name: firstName }) : t('Bonjour')}
            <span className="dot">.</span>
          </h1>
          <p className="lead">{t('Suivi des remboursements de vos commandes marketplace.')}</p>
          {can('agent') && !!d?.shops && (
            <Link to="/imports" className="btn primary">
              <FileUp size={16} aria-hidden /> {t('Importer un bon')}
            </Link>
          )}
        </div>
        <SlipArt />
      </header>

      {dashboard.isError ? (
        <p className="alert error">{dashboard.error.message}</p>
      ) : !d ? (
        <Loader />
      ) : (
        <div className="stack-lg">
          {(d.shops === 0 || d.imports === 0) && <GettingStarted data={d} />}
          <Todo data={d} />
          <div className="two-cols">
            <Month data={d} />
            <Subscription />
          </div>
          {d.recent.length > 0 && <Recent data={d} />}
        </div>
      )}
    </div>
  )
}

/** Les trois gestes pour démarrer ; disparaît dès qu'une boutique et un bon existent. */
function GettingStarted({ data }: { data: Data }) {
  const { can } = useAuth()
  const tiles = [
    {
      icon: <Store size={22} aria-hidden />,
      title: t('Connectez votre boutique'),
      text: t('PrestaShop, WooCommerce ou Shopify : l’agent y retrouve les commandes et change leur statut.'),
      done: data.shops > 0,
      action: can('admin') ? { to: '/boutiques', label: t('Ajouter une boutique') } : null,
    },
    {
      icon: <FileUp size={22} aria-hidden />,
      title: t('Déposez un bon de retour'),
      text: t('{formats}, une ou plusieurs pages. L’IA lit les articles et les marques R / G.', { formats: bonFormats() }),
      done: data.imports > 0,
      action: can('agent') && data.shops > 0 ? { to: '/imports', label: t('Importer un bon') } : null,
    },
    {
      icon: <ClipboardCheck size={22} aria-hidden />,
      title: t('Validez les remboursements'),
      text: t('Vérifiez chaque décision total ou partiel, puis appliquez le statut dans la boutique.'),
      done: false,
      action: null,
    },
  ]
  return (
    <section className="card">
      <h2 className="card-title">{t('Pour commencer')}</h2>
      <div className="start-grid">
        {tiles.map((tile, i) => (
          <div key={tile.title} className={`start-tile${tile.done ? ' done' : ''}`}>
            <span className="start-icon">{tile.done ? <Check size={22} aria-hidden /> : tile.icon}</span>
            <span className="step-label">{t('Étape {n}', { n: i + 1 })}</span>
            <strong>{tile.title}</strong>
            <p className="muted small">{tile.text}</p>
            {tile.done ? (
              <span className="badge ok">{t('Fait')}</span>
            ) : (
              tile.action && (
                <Link to={tile.action.to} className="btn primary small">
                  {tile.action.label}
                </Link>
              )
            )}
          </div>
        ))}
      </div>
    </section>
  )
}

function Todo({ data }: { data: Data }) {
  const todo = data.todo
  const tiles: { label: string; value: number; hint: string; tone: string; state: Situation }[] = [
    { state: 'running', label: t('En cours de lecture'), value: todo.reading, hint: t('bons en attente ou en lecture'), tone: '' },
    {
      state: 'to_validate',
      label: t('À valider'),
      value: todo.to_validate,
      hint: t('décisions sûres, en un clic'),
      tone: todo.to_validate ? 'warn' : 'ok',
    },
    {
      state: 'to_review',
      label: t('À vérifier'),
      value: todo.to_review,
      hint: t('marque illisible, commande douteuse…'),
      tone: todo.to_review ? 'warn' : 'ok',
    },
    {
      state: 'to_apply',
      label: t('À appliquer'),
      value: todo.to_apply,
      hint: todo.apply_issues ? t('dont {n} en échec', { n: n(todo.apply_issues) }) : t('validées, statut à changer'),
      tone: todo.apply_issues ? 'warn' : todo.to_apply ? '' : 'ok',
    },
  ]
  return (
    <section>
      <h2 className="section-title">{t('À traiter')}</h2>
      <div className="kpi-grid">
        {tiles.map((k) => (
          <Link key={k.label} to={`/imports?state=${k.state}`} className={`card kpi ${k.tone}`}>
            <span className="kpi-label">{k.label}</span>
            <span className="kpi-value">
              <CountUp value={k.value} />
            </span>
            <span className="kpi-hint">{k.hint}</span>
          </Link>
        ))}
      </div>
    </section>
  )
}

const percent = (value: number) => value.toLocaleString(locale(), { style: 'percent', maximumFractionDigits: 0 })

/** « décembre 2026 » / « December 2026 », dans la langue en cours. */
const currentMonth = () => new Date().toLocaleDateString(locale(), { month: 'long', year: 'numeric' })

function Month({ data }: { data: Data }) {
  const m = data.month
  const month = currentMonth()
  const parts = [
    { label: t('Remboursement total'), value: m.total, css: 'total' },
    { label: t('Remboursement partiel'), value: m.partial, css: 'partial' },
    { label: t('Tout gardé'), value: m.kept, css: 'kept' },
    { label: t('Indéterminé'), value: m.undetermined, css: 'undetermined' },
  ]
  return (
    <section className="card">
      <h2 className="card-title">{t('Ce mois-ci')}</h2>
      <p className="muted small month-sub">{month}</p>
      <div className="figure-main">
        <span className="kpi-value">
          <CountUp value={m.orders} />
        </span>
        <span className="muted">
          {tn(m.orders, 'commande lue', 'commandes lues')} {tn(m.imports, 'sur {n} bon', 'sur {n} bons')} (
          {tn(m.pages, '{n} page', '{n} pages')})
        </span>
      </div>
      {m.orders > 0 && (
        <div className="share" aria-hidden>
          {parts
            .filter((p) => p.value > 0)
            .map((p) => (
              <span
                key={p.css}
                className={p.css}
                style={{ flexGrow: p.value }}
                title={`${p.label} : ${n(p.value)} (${percent(p.value / m.orders)})`}
              />
            ))}
        </div>
      )}
      <dl className="figures">
        {parts.map((p) => (
          <Figure key={p.css} label={p.label} value={p.value} css={p.css} />
        ))}
      </dl>
      <p className="month-applied">
        <Check size={16} aria-hidden /> <strong>{n(m.applied)}</strong>{' '}
        {tn(m.applied, 'statut changé dans la boutique', 'statuts changés dans la boutique')}
      </p>
    </section>
  )
}

function Figure({ label, value, css }: { label: string; value: number; css: string }) {
  return (
    <div className="figure">
      <dt>
        <span className={`legend-dot ${css}`} aria-hidden />
        {label}
      </dt>
      <dd>{n(value)}</dd>
    </div>
  )
}

function Subscription() {
  const billing = useBilling().data
  if (!billing) return <section className="card" />
  const rows: [string, ReactNode][] = [
    [t('Crédits disponibles'), <strong key="b">{billing.unlimited ? t('Illimités') : n(billing.balance)}</strong>],
    [
      t('Crédits utilisés ce mois'),
      billing.pages_per_month
        ? t('{used} / {included} incluses', { used: n(billing.used_this_month), included: n(billing.pages_per_month) })
        : n(billing.used_this_month),
    ],
    [t('Boutiques'), `${billing.shops_used} / ${limit(billing.max_shops)}`],
  ]
  if (billing.current_period_end) rows.push([t('Renouvellement'), formatDate(billing.current_period_end)])
  return (
    <section className="card">
      <div className="card-head">
        <h2 className="card-title">{t('Formule {plan}', { plan: billing.plan.name })}</h2>
        <Link to="/abonnement" className="btn ghost small">
          {t('Gérer')}
        </Link>
      </div>
      {!!billing.pages_per_month && (
        <div
          className="meter"
          role="meter"
          aria-label={t('Crédits utilisés ce mois')}
          aria-valuemin={0}
          aria-valuemax={billing.pages_per_month}
          aria-valuenow={Math.min(billing.used_this_month, billing.pages_per_month)}
        >
          <span style={{ width: `${Math.min(100, (billing.used_this_month / billing.pages_per_month) * 100)}%` }} />
        </div>
      )}
      <dl className="figures">
        {rows.map(([label, value]) => (
          <div key={label} className="figure">
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      <p className="muted small">{t('1 crédit = 1 page lue par l’IA ; une page en échec est recréditée.')}</p>
    </section>
  )
}

function Recent({ data }: { data: Data }) {
  return (
    <section className="card table-card">
      <div className="card-head pad">
        <h2 className="card-title">{t('Derniers bons déposés')}</h2>
        <Link to="/imports" className="btn ghost small">
          {t('Tous les imports')}
        </Link>
      </div>
      <table className="table">
        <thead>
          <tr>
            <th>{t('Fichier')}</th>
            <th>{t('Boutique')}</th>
            <th>{t('État')}</th>
            <th className="num">{t('Commandes')}</th>
            <th>{t('Décisions')}</th>
            <th>{t('Déposé le')}</th>
          </tr>
        </thead>
        <tbody>
          {data.recent.map((i) => (
            <tr key={i.id}>
              <td>
                <Link to={`/imports/${i.id}`} className="strong-link">
                  {i.filename}
                </Link>
                <div className="muted small">{tn(i.page_count, '{n} page', '{n} pages')}</div>
              </td>
              <td>{i.shop_name ?? '—'}</td>
              <td>
                <span className={`badge ${IMPORT_STATUS[i.status].tone}`}>{IMPORT_STATUS[i.status].label}</span>
              </td>
              <td className="num">{i.orders}</td>
              <td>
                {i.pending > 0 && <span className="badge warn">{t('{n} en attente', { n: i.pending })}</span>}
                {i.applied > 0 && <span className="badge ok">{tn(i.applied, '{n} appliquée', '{n} appliquées')}</span>}
                {i.pending === 0 && i.applied === 0 && <span className="muted">—</span>}
              </td>
              <td>{formatDateTime(i.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}
