import {
  ArrowRight,
  Check,
  Columns2,
  CreditCard,
  FileText,
  PenLine,
  Play,
  Scale,
  SearchCheck,
  ShieldCheck,
  Store,
  X,
} from 'lucide-react'
import type { LucideIcon } from 'lucide-react'
import { useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { PenMark, SlipArt } from '../components/Motion'
import { LangSwitch, num, t, tn } from '../i18n'
import { bonFormats } from '../lib/imports'
import { organisationsFact, useOffer } from '../lib/billing'
import type { Offer, Plan } from '../lib/billing'
import Loader from '../components/Loader'

// Tant que l'offre n'est pas chargée (ou si le serveur ne répond pas).
const DEFAULT_CONTACT = 'contact@sahaza-group.com'
const YEAR = new Date().getFullYear()

/** Page d'accueil publique : présentation, tarifs et accès à l'essai. */
export default function Landing() {
  const { isAuthenticated } = useAuth()
  const offer = useOffer()
  const signupOpen = offer.data?.signup_open ?? true
  const contact = offer.data?.contact_email ?? DEFAULT_CONTACT
  const [videoOpen, setVideoOpen] = useState(false)

  return (
    <div className="landing">
      <header className="landing-header">
        <div className="landing-wrap">
          <Brand />
          <nav className="landing-nav">
            <LangSwitch />
            <a href="#tarifs" className="landing-link hide-mobile">
              {t('Tarifs')}
            </a>
            {isAuthenticated ? (
              <Link to="/" className="btn primary hide-mobile">
                {t('Ouvrir l’application')}
              </Link>
            ) : (
              <>
                <Link to="/connexion" className="landing-link">
                  {t('Connexion')}
                </Link>
                {signupOpen && (
                  <Link to="/inscription" className="btn primary hide-mobile">
                    {t('Essai gratuit')}
                  </Link>
                )}
              </>
            )}
          </nav>
        </div>
      </header>

      <main>
        <section className="landing-hero">
          <div className="landing-wrap">
            <div className="hero-main">
              <p className="eyebrow">{t('Service après-vente · propulsé par l’IA')}</p>
              <h1>
                {t('Vos retours clients, enfin')} <em>{t('traités')}</em> {t('sans ressaisie.')}
              </h1>
              <p className="landing-lead">
                {t(
                  'SAH-IA lit vos bons de retour marketplace, même annotés à la main, et décide pour chaque commande : remboursement total ou partiel.',
                )}
              </p>
              <div className="landing-cta">
                <Link to={startPath(isAuthenticated, signupOpen)} className="btn primary big">
                  {isAuthenticated
                    ? t('Ouvrir l’application')
                    : signupOpen
                      ? t('Commencer gratuitement')
                      : t('Se connecter')}
                  <ArrowRight size={17} aria-hidden />
                </Link>
                <button type="button" className="btn ghost big" onClick={() => setVideoOpen(true)}>
                  <Play size={16} aria-hidden />
                  {t('Voir la vidéo')}
                </button>
              </div>
              {signupOpen && (
                <p className="small">
                  {offer.data
                    ? tn(
                        offer.data.trial_pages,
                        '{n} crédit offert à l’inscription · sans carte bancaire',
                        '{n} crédits offerts à l’inscription · sans carte bancaire',
                      )
                    : t('Crédits offerts à l’inscription · sans carte bancaire')}
                </p>
              )}
            </div>
            <Preview />
            <HeroFacts offer={offer.data} />
          </div>
        </section>

        <Features />
        <Pricing offer={offer.data} failed={offer.isError} isAuthenticated={isAuthenticated} />
      </main>

      <footer className="landing-footer">
        <div className="landing-wrap">
          <Brand />
          <div className="landing-footer-links">
            <a href={`mailto:${contact}`}>{contact}</a>
            <span>© {YEAR} Sahaza Group — SAH-IA {t('SAV')}</span>
          </div>
        </div>
      </footer>
      {videoOpen && <VideoDialog onClose={() => setVideoOpen(false)} />}
    </div>
  )
}

function startPath(isAuthenticated: boolean, signupOpen: boolean) {
  return isAuthenticated ? '/' : signupOpen ? '/inscription' : '/connexion'
}

function Brand() {
  return (
    <div className="landing-brand">
      <img src="/brand/logo-group.svg" alt="Sahaza Group" />
      <span>
        SAH<em>-IA</em> {t('SAV')}
      </span>
    </div>
  )
}

/** Exemple illustratif : un bon annoté à la main et ce que l'IA en déduit (données fictives). */
function Preview() {
  const lines: [string, 'R' | 'G'][] = [
    [t('Robe fleurie'), 'R'],
    [t('Chemise en lin'), 'G'],
    [t('Baskets cuir'), 'R'],
  ]
  const fields: [string, string, 'ok' | 'wait'][] = [
    [t('Commande retrouvée'), '#20481', 'ok'],
    [t('Articles'), t('2 à rembourser · 1 gardé'), 'ok'],
    [t('Décision à valider'), t('Remboursement partiel'), 'wait'],
  ]
  return (
    <figure className="preview">
      <figcaption className="preview-bar">
        <span>{t('Bon de retour')}</span>
        <small>{t('Exemple')}</small>
      </figcaption>
      <div className="preview-body">
        <ul className="preview-doc">
          {lines.map(([name, mark], i) => (
            <li key={name} className={mark === 'R' ? 'r' : undefined}>
              {name}
              <PenMark mark={mark} delay={0.9 + i * 0.5} />
            </li>
          ))}
        </ul>
        <dl className="preview-data">
          {fields.map(([label, value, tone]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd className={tone}>{value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </figure>
  )
}

/** Trois repères courts sous l'accroche ; le prix vient de l'offre du serveur. */
function HeroFacts({ offer }: { offer: Offer | undefined }) {
  const prices = (offer?.plans ?? []).flatMap((plan) => (plan.price_eur ? [plan.price_eur] : []))
  const facts: [LucideIcon, string][] = [
    [Store, t('PrestaShop, WooCommerce et Shopify')],
    [ShieldCheck, t('Rien ne part sans votre validation')],
  ]
  if (prices.length) facts.push([CreditCard, t('Dès {price} € HT / mois', { price: Math.min(...prices) })])
  return (
    <ul className="hero-facts">
      {facts.map(([Icon, text]) => (
        <li key={text}>
          <Icon size={18} strokeWidth={1.7} aria-hidden />
          {text}
        </li>
      ))}
    </ul>
  )
}

/** Vidéo complète, avec le son, dans une fenêtre (Échap, croix ou clic à côté pour fermer). */
function VideoDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  // useLayoutEffect : fermer avant le retrait de la page rend le focus au bouton d'ouverture.
  useLayoutEffect(() => {
    const el = dialog.current
    if (el && !el.open) el.showModal()
    return () => el?.close()
  }, [])
  return (
    <dialog
      ref={dialog}
      className="video-dialog"
      aria-label={t('Vidéo de présentation de SAH-IA SAV')}
      onCancel={(e) => {
        e.preventDefault()
        onClose()
      }}
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <button type="button" className="video-close" onClick={onClose} aria-label={t('Fermer')}>
        <X size={22} aria-hidden />
      </button>
      <video
        src="/videos/sah-ia-sav-remboursement.mp4"
        poster="/videos/sah-ia-sav-remboursement.jpg"
        width={1920}
        height={1080}
        autoPlay
        playsInline
        controls
      />
    </dialog>
  )
}

function Features() {
  const items: { icon: LucideIcon; title: string; text: string; art: ReactNode; wide?: boolean }[] = [
    {
      icon: FileText,
      title: t('Tous vos bons'),
      text: t('{formats}, une ou plusieurs pages, déposés en une fois.', { formats: bonFormats() }),
      art: <SlipArt />,
      wide: true,
    },
    {
      icon: PenLine,
      title: t('Marques manuscrites lues'),
      text: t('R pour retourné, G pour gardé, quantités partielles : l’IA lit ce qui est écrit à la main et signale ses doutes.'),
      art: (
        <div className="pens" aria-hidden>
          <PenMark mark="R" delay={0.3} />
          <PenMark mark="G" delay={0.7} />
        </div>
      ),
    },
    {
      icon: SearchCheck,
      title: t('Commande retrouvée'),
      text: t('Chaque bon est rattaché à sa commande, puis recoupé par EAN, référence ou total payé.'),
      art: (
        <div className="signoff" aria-hidden>
          <SearchCheck size={17} />
          <span className="mono">#20481</span>
          <Check size={16} className="found" />
        </div>
      ),
    },
    {
      icon: Scale,
      title: t('Total ou partiel'),
      text: t('La décision est calculée pour chaque commande, avec ses raisons. Les cas incertains vous sont soumis.'),
      art: (
        <div className="verdicts" aria-hidden>
          <span>
            <PenMark mark="R" delay={0.2} /> <PenMark mark="R" delay={0.5} /> <PenMark mark="R" delay={0.8} />
            <b>{t('Total')}</b>
          </span>
          <span>
            <PenMark mark="R" delay={0.4} /> <PenMark mark="G" delay={0.7} /> <PenMark mark="R" delay={1} />
            <b>{t('Partiel')}</b>
          </span>
        </div>
      ),
      wide: true,
    },
    {
      icon: Columns2,
      title: t('Vous gardez la main'),
      text: t('Le bon à gauche, la lecture à droite : corrigez en un clic. Rien ne part sans votre validation.'),
      art: (
        <div className="signoff" aria-hidden>
          <span className="mono">#20481</span>
          <span className="badge info">{t('Partiel')}</span>
          <span className="signoff-ok">
            <Check size={15} /> {t('Validée')}
          </span>
        </div>
      ),
      wide: true,
    },
    {
      icon: Store,
      title: t('Boutique à jour'),
      text: t('Le statut change dans PrestaShop ou WooCommerce, une étiquette est posée dans Shopify. Un essai à blanc précède l’envoi.'),
      art: (
        <div className="signoff" aria-hidden>
          <Store size={17} />
          <ArrowRight size={15} className="go" />
          <span className="signoff-ok">{t('Remboursé')}</span>
        </div>
      ),
    },
  ]
  return (
    <section id="fonctionnalites" className="landing-features">
      <div className="landing-wrap">
        <p className="eyebrow">{t('Fonctionnalités')}</p>
        <h2>{t('Du bon annoté à la main au statut à jour dans la boutique.')}</h2>
        <div className="bento">
          {items.map(({ icon: Icon, title, text, art, wide }) => (
            <div key={title} className={wide ? 'wide' : undefined}>
              <div>
                <span className="feature-icon">
                  <Icon size={20} strokeWidth={1.7} aria-hidden />
                </span>
                <h3>{title}</h3>
                <p>{text}</p>
              </div>
              {art}
            </div>
          ))}
        </div>
      </div>
    </section>
  )
}

function Pricing({
  offer,
  failed,
  isAuthenticated,
}: {
  offer: Offer | undefined
  failed: boolean
  isAuthenticated: boolean
}) {
  return (
    <section id="tarifs" className="landing-pricing">
      <div className="landing-wrap">
        <p className="eyebrow">{t('Tarifs')}</p>
        <h2>{t('Vous payez ce que vous traitez.')}</h2>
        {!offer && !failed ? (
          <Loader />
        ) : !offer ? (
          <p className="landing-lead">
            {t('Les tarifs sont momentanément indisponibles. Écrivez-nous : {email}', { email: DEFAULT_CONTACT })}
          </p>
        ) : (
          <>
            <p className="landing-lead">
              {t(
                '1 crédit = 1 page lue par l’IA. Besoin de plus ? Ajoutez une recharge de {pages} crédits à {price} € HT, valable {months} mois.',
                {
                  pages: num(offer.pack.pages),
                  price: offer.pack.price_eur,
                  months: Math.round(offer.pack.validity_days / 30.4),
                },
              )}
            </p>
            <div className="plan-grid">
              {offer.plans.map((plan) => (
                <PlanCard
                  key={plan.code}
                  plan={plan}
                  trialPages={offer.trial_pages}
                  signupOpen={offer.signup_open}
                  contact={offer.contact_email}
                  isAuthenticated={isAuthenticated}
                />
              ))}
            </div>
            <CreditRules />
          </>
        )}
      </div>
    </section>
  )
}

function PlanCard({
  plan,
  trialPages,
  signupOpen,
  contact,
  isAuthenticated,
}: {
  plan: Plan
  trialPages: number
  signupOpen: boolean
  contact: string
  isAuthenticated: boolean
}) {
  const volume =
    plan.code === 'trial'
      ? tn(trialPages, '{n} crédit offert', '{n} crédits offerts')
      : plan.pages_per_month
        ? t('{n} crédits par mois', { n: num(plan.pages_per_month) })
        : t('volume sur mesure')
  const facts = [
    plan.max_shops === null ? t('Boutiques illimitées') : tn(plan.max_shops, '{n} boutique', '{n} boutiques'),
    plan.max_users === null ? t('Utilisateurs illimités') : tn(plan.max_users, '{n} utilisateur', '{n} utilisateurs'),
    organisationsFact(plan),
    t('PrestaShop, WooCommerce et Shopify'),
  ].filter((fact) => fact !== null)
  const featured = plan.featured
  const buttonClass = `btn block ${featured ? 'primary' : 'ghost'}`
  return (
    <div className={`card plan-card ${featured ? 'featured' : ''}`}>
      {featured && <span className="landing-flag">{t('Recommandé')}</span>}
      <h3>{plan.name}</h3>
      <p className="muted small landing-plan-text">{plan.description}</p>
      <div className="plan-price">
        {plan.price_eur === null ? t('Sur devis') : t('{value} €', { value: plan.price_eur })}
        {!!plan.price_eur && <> <span>{t('HT / mois')}</span></>}
      </div>
      <strong className="landing-volume">{volume}</strong>
      <ul className="plan-facts">
        {facts.map((fact) => (
          <li key={fact}>
            <Check size={15} aria-hidden /> {fact}
          </li>
        ))}
      </ul>
      <div className="plan-action">
        {plan.code !== 'trial' && !plan.self_serve ? (
          <a href={`mailto:${contact}`} className={buttonClass}>
            {t('Demander un devis')}
          </a>
        ) : (
          <Link
            to={isAuthenticated ? '/abonnement' : startPath(false, signupOpen)}
            className={buttonClass}
          >
            {plan.code === 'trial' ? t('Commencer') : t('Choisir {plan}', { plan: plan.name })}
          </Link>
        )}
      </div>
    </div>
  )
}

function CreditRules() {
  const rows = [
    [t('Page lue par l’IA (PDF, scan ou photo)'), t('1 crédit')],
    [t('Recherche de la commande dans la boutique'), t('Inclus')],
    [t('Corrections, validation et calcul des décisions'), t('Inclus')],
    [t('Changement de statut dans la boutique'), t('Inclus')],
    [t('Page non lue'), t('Recréditée')],
  ]
  return (
    <div className="credit-rules">
      <h3>{t('Comment les crédits sont décomptés')}</h3>
      <dl className="card">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}
