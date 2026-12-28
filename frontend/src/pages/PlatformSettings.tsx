import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, CircleAlert, Eye, EyeOff, PackagePlus, RefreshCw, Star } from 'lucide-react'
import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { date, num, t, tn } from '../i18n'
import { api } from '../lib/api'
import { euros, money, planName, usePlatformSettings } from '../lib/billing'
import type { AiModel, AiPrices, GeneralSettings, PackSettings, PlanSettings, PlatformSettings } from '../lib/billing'
import Waiting from '../components/Loader'

/* ---------- Champs ---------- */

/** Nombre entier ; `empty` : ce que veut dire un champ vide (illimité, sur devis…). */
function NumberField({
  label, value, onChange, min = 1, max, unit, empty,
}: {
  label: string
  value: number | null
  onChange: (value: number | null) => void
  min?: number
  max: number
  unit?: string
  empty?: string
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <span className="input-unit">
        <input
          type="number"
          step={1}
          min={min}
          max={max}
          required={!empty}
          placeholder={empty}
          value={value ?? ''}
          onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
        />
        {unit && <small>{unit}</small>}
      </span>
    </label>
  )
}

function TextField({
  label, value, onChange, max, required, type = 'text', placeholder, pattern, title,
}: {
  label: string
  value: string
  onChange: (value: string) => void
  max: number
  required?: boolean
  type?: 'text' | 'email'
  placeholder?: string
  pattern?: string
  title?: string
}) {
  return (
    <label className="field">
      <span>{label}</span>
      <input
        type={type}
        maxLength={max}
        required={required}
        placeholder={placeholder}
        pattern={pattern}
        title={title}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}

function Switch({
  checked, onChange, children, hint,
}: {
  checked: boolean
  onChange: (value: boolean) => void
  children: ReactNode
  hint?: string
}) {
  return (
    <label className="switch">
      <input type="checkbox" role="switch" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>
        {children}
        {hint && <small>{hint}</small>}
      </span>
    </label>
  )
}

function StripeField({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <TextField
      label={t('Tarif Stripe')}
      value={value}
      onChange={onChange}
      max={100}
      placeholder="price_…"
      pattern="price_[A-Za-z0-9_]+"
      title={t('Identifiant qui commence par price_, copié depuis Stripe')}
    />
  )
}

/* ---------- Enregistrement ---------- */

/** Brouillon d'un groupe de réglages : modifié à l'écran, envoyé en une fois. */
function useDraft<T extends object>(path: string, saved: T) {
  const queryClient = useQueryClient()
  const [changes, setChanges] = useState<Partial<T>>({})
  const [done, setDone] = useState(false)
  const draft = { ...saved, ...changes }
  const dirty = (Object.keys(changes) as (keyof T)[]).some((key) => changes[key] !== saved[key])
  const save = useMutation({
    mutationFn: () => api<PlatformSettings>(`/admin/settings/${path}`, { method: 'PUT', body: JSON.stringify(draft) }),
    onSuccess: (data) => {
      queryClient.setQueryData(['admin', 'settings'], data)
      setChanges({})
      setDone(true)
      void queryClient.invalidateQueries({ queryKey: ['admin', 'tenants'] })
      void queryClient.invalidateQueries({ queryKey: ['offer'] })
      void queryClient.invalidateQueries({ queryKey: ['billing'] })
    },
  })
  return {
    draft,
    dirty,
    done: done && !dirty,
    save,
    set: (patch: Partial<T>) => {
      setDone(false)
      save.reset()
      setChanges((current) => ({ ...current, ...patch }))
    },
    cancel: () => {
      save.reset()
      setChanges({})
    },
    onSubmit: (e: FormEvent) => {
      e.preventDefault()
      save.mutate()
    },
  }
}

function SaveBar({ form }: { form: Pick<ReturnType<typeof useDraft>, 'dirty' | 'done' | 'save' | 'cancel'> }) {
  return (
    <div className="save-bar">
      {form.save.isError && (
        <div className="alert error" role="alert">
          {form.save.error.message}
        </div>
      )}
      <div className="actions">
        {form.done && (
          <span className="ok-text" role="status">
            <Check size={15} aria-hidden /> {t('Enregistré')}
          </span>
        )}
        {form.dirty && (
          <button type="button" className="btn ghost" onClick={form.cancel} disabled={form.save.isPending}>
            {t('Annuler')}
          </button>
        )}
        <button className="btn primary" disabled={!form.dirty || form.save.isPending}>
          {form.save.isPending ? t('Enregistrement…') : t('Enregistrer')}
        </button>
      </div>
    </div>
  )
}

function Loader({ children }: { children: (settings: PlatformSettings) => ReactNode }) {
  const settings = usePlatformSettings()
  if (settings.isPending) return <Waiting />
  if (settings.isError) return <p className="alert error">{settings.error.message}</p>
  return children(settings.data)
}

/* ---------- Abonnements ---------- */

export function PlansPanel() {
  return (
    <Loader>
      {(settings) => (
        <>
          <p className="muted panel-note">
            {t(
              'Un changement est visible tout de suite sur la page d’accueil. Les limites s’appliquent aussitôt aux clients, les crédits à leur prochain mois.',
            )}{' '}
            {settings.services.payment === 'stripe' &&
              t('Les abonnés actuels gardent le prix auquel ils ont souscrit.')}
          </p>
          <div className="settings-grid">
            {settings.plans.map((plan) => (
              <PlanForm
                key={plan.code}
                plan={plan}
                devPages={settings.services.dev_trial_pages}
                creditCost={settings.ai.models.find((m) => m.id === settings.general.openai_model)?.credit_cost_eur}
              />
            ))}
            <PackForm pack={settings.pack} />
          </div>
        </>
      )}
    </Loader>
  )
}

function PlanForm({
  plan,
  devPages,
  creditCost,
}: {
  plan: PlanSettings
  devPages: number | null
  /** Coût de l'IA par crédit ; absent si le prix du modèle utilisé n'est pas connu. */
  creditCost: number | undefined
}) {
  const form = useDraft(`plans/${plan.code}`, plan)
  const { draft, set } = form
  const trial = plan.code === 'trial'
  return (
    <form className={`card settings-card${draft.visible ? '' : ' is-hidden'}`} onSubmit={form.onSubmit}>
      <header>
        <div>
          <h2 className="card-title">{planName(draft)}</h2>
          <p className="muted small">
            {tn(plan.subscribers, '{n} organisation sur cette formule', '{n} organisations sur cette formule')}
          </p>
        </div>
        <span className="settings-price">{euros(draft.price_eur)}</span>
      </header>

      <div className="settings-fields">
        <TextField label={t('Nom')} value={draft.name_fr} onChange={(name_fr) => set({ name_fr })} max={40} required />
        <TextField label={t('Nom en anglais')} value={draft.name_en} onChange={(name_en) => set({ name_en })} max={40} />
        <div className="wide">
          <TextField
            label={t('Présentation')}
            value={draft.description_fr}
            onChange={(description_fr) => set({ description_fr })}
            max={200}
          />
        </div>
        <div className="wide">
          <TextField
            label={t('Présentation en anglais')}
            value={draft.description_en}
            onChange={(description_en) => set({ description_en })}
            max={200}
          />
        </div>
        {trial ? (
          <NumberField
            label={t('Crédits offerts à l’inscription')}
            value={draft.signup_pages}
            onChange={(value) => set({ signup_pages: value ?? 0 })}
            min={0}
            max={100_000}
            unit={t('crédits')}
          />
        ) : (
          <>
            <NumberField
              label={t('Prix par mois')}
              value={draft.price_eur}
              onChange={(price_eur) => set({ price_eur })}
              max={100_000}
              unit={t('€ HT')}
              empty={t('Sur devis')}
            />
            <NumberField
              label={t('Crédits par mois')}
              value={draft.pages_per_month}
              onChange={(pages_per_month) => set({ pages_per_month })}
              max={1_000_000}
              unit={t('crédits')}
              empty={t('Sur mesure')}
            />
          </>
        )}
        <NumberField
          label={t('Boutiques')}
          value={draft.max_shops}
          onChange={(max_shops) => set({ max_shops })}
          max={10_000}
          empty={t('Illimité')}
        />
        <NumberField
          label={t('Utilisateurs')}
          value={draft.max_users}
          onChange={(max_users) => set({ max_users })}
          max={10_000}
          empty={t('Illimité')}
        />
        {!trial && <StripeField value={draft.stripe_price} onChange={(stripe_price) => set({ stripe_price })} />}
      </div>
      {creditCost !== undefined && !!draft.price_eur && !!draft.pages_per_month && (
        <p className="ai-share">
          {t('Coût de l’IA si tous les crédits sont utilisés : {cost} par mois, soit {share} % du prix.', {
            cost: money(creditCost * draft.pages_per_month, 'EUR'),
            share: num(Math.round(((creditCost * draft.pages_per_month) / draft.price_eur) * 100)),
          })}
        </p>
      )}
      {!trial && (
        <p className="muted small">
          {t('Un client peut créer autant d’organisations en plus que d’utilisateurs. Aucune en essai.')}
        </p>
      )}

      {trial ? (
        devPages !== null && (
          <p className="muted small">
            {t('Sur ce serveur de développement, un nouveau compte reçoit {n} crédits au lieu de ce nombre.', {
              n: num(devPages),
            })}
          </p>
        )
      ) : (
        <div className="switches">
          <Switch checked={draft.visible} onChange={(visible) => set({ visible })}>
            {draft.visible ? <Eye size={15} aria-hidden /> : <EyeOff size={15} aria-hidden />} {t('Visible')}
          </Switch>
          <Switch checked={draft.self_serve} onChange={(self_serve) => set({ self_serve })}>
            {t('Achat en ligne')}
          </Switch>
          <Switch checked={draft.featured} onChange={(featured) => set({ featured })}>
            <Star size={15} aria-hidden /> {t('Recommandée')}
          </Switch>
        </div>
      )}
      <SaveBar form={form} />
    </form>
  )
}

function PackForm({ pack }: { pack: PackSettings }) {
  const form = useDraft('pack', pack)
  const { draft, set } = form
  // Un champ vidé pendant la saisie reste vide (NaN n'est pas envoyé : le champ est obligatoire).
  const number = (key: 'pages' | 'price_eur' | 'validity_days') => ({
    value: Number.isNaN(draft[key]) ? null : draft[key],
    onChange: (value: number | null) => set({ [key]: value ?? Number.NaN }),
  })
  return (
    <form className="card settings-card" onSubmit={form.onSubmit}>
      <header>
        <div>
          <h2 className="card-title">
            <PackagePlus size={18} aria-hidden /> {t('Recharge')}
          </h2>
          <p className="muted small">{t('Crédits achetés en plus, utilisés après ceux du mois.')}</p>
        </div>
        <span className="settings-price">{euros(Number.isNaN(draft.price_eur) ? 0 : draft.price_eur)}</span>
      </header>
      <div className="settings-fields">
        <NumberField label={t('Nombre de crédits')} {...number('pages')} max={1_000_000} unit={t('crédits')} />
        <NumberField label={t('Prix')} {...number('price_eur')} max={100_000} unit={t('€ HT')} />
        <NumberField label={t('Durée de validité')} {...number('validity_days')} max={3650} unit={t('jours')} />
        <StripeField value={draft.stripe_price} onChange={(stripe_price) => set({ stripe_price })} />
      </div>
      <SaveBar form={form} />
    </form>
  )
}

/* ---------- Réglages ---------- */

export function GeneralPanel() {
  return (
    <Loader>
      {(settings) => (
        <div className="stack-lg">
          <GeneralForm general={settings.general} ai={settings.ai} />
          <Services services={settings.services} />
        </div>
      )}
    </Loader>
  )
}

function modelText(model: AiModel) {
  if (model.id === 'gpt-6-luna') return t('Le moins cher. À essayer sur vos bons : il peut manquer des marques écrites à la main.')
  if (model.id === 'gpt-6.1-terra') return t('Bon équilibre : conçu pour lire les images, à prix doux.')
  if (model.id === 'gpt-6.2-sol') return t('Plus puissant : pour les bons difficiles à lire.')
  return t('Le plus puissant et le plus cher : rarement utile pour des bons.')
}

/** Date du dernier relevé des prix, fait chaque mois par le serveur, et relevé immédiat. */
function PriceCheck({ ai }: { ai: AiPrices }) {
  const queryClient = useQueryClient()
  const check = useMutation({
    mutationFn: () => api<PlatformSettings>('/admin/settings/ai-prices', { method: 'POST' }),
    onSuccess: (data) => {
      queryClient.setQueryData(['admin', 'settings'], data)
      void queryClient.invalidateQueries({ queryKey: ['admin', 'price-alert'] })
    },
  })
  return (
    <div className="price-check">
      <div className="muted small">
        <p>
          {t('Prix OpenAI vérifiés le {date}, convertis à 1 € = {rate} $. Le coût par crédit dépend du contenu des bons.', {
            date: date(ai.checked_on),
            rate: num(ai.usd_per_eur),
          })}{' '}
          <a href="https://developers.openai.com/api/docs/pricing" target="_blank" rel="noreferrer">
            {t('Voir les tarifs OpenAI')}
          </a>
        </p>
        {check.isError ? (
          <p className="warn-text">{check.error.message}</p>
        ) : ai.failed ? (
          <p className="warn-text">{t('La dernière vérification n’a pas abouti : nouvel essai automatique demain.')}</p>
        ) : (
          <p>{check.isSuccess ? t('Prix à jour.') : t('Vérification automatique au début de chaque mois.')}</p>
        )}
      </div>
      <button type="button" className="btn ghost small" disabled={check.isPending} onClick={() => check.mutate()}>
        <RefreshCw size={14} /> {check.isPending ? t('Vérification…') : t('Vérifier maintenant')}
      </button>
    </div>
  )
}

function ModelPicker({ ai, value, onChange }: { ai: AiPrices; value: string; onChange: (id: string) => void }) {
  const custom = !ai.models.some((m) => m.id === value)
  return (
    <fieldset className="model-picker wide">
      <legend>{t('Modèle OpenAI')}</legend>
      {ai.models.map((m) => (
        <label key={m.id} className="model-option">
          <input
            type="radio"
            name="openai-model"
            checked={m.id === value}
            onChange={() => onChange(m.id)}
          />
          <span className="model-main">
            <strong>
              {m.id} {m.recommended && <span className="badge ok">{t('Conseillé')}</span>}
              {!m.listed && <span className="badge warn">{t('Absent des tarifs OpenAI')}</span>}
            </strong>
            <small>{modelText(m)}</small>
            <small>
              {t('Tarif OpenAI par million de jetons : {input} envoyés, {output} reçus', {
                input: money(m.input_usd, 'USD'),
                output: money(m.output_usd, 'USD'),
              })}
            </small>
            {m.changed_on && m.previous_input_usd !== null && m.previous_output_usd !== null && (
              <small className="price-change">
                {t('Changé le {date}. Avant : {input} envoyés, {output} reçus', {
                  date: date(m.changed_on),
                  input: money(m.previous_input_usd, 'USD'),
                  output: money(m.previous_output_usd, 'USD'),
                })}
              </small>
            )}
          </span>
          <span className="model-cost">
            <strong>{money(m.credit_cost_eur, 'EUR', 3)}</strong>
            <small>{t('par crédit')}</small>
            <small>
              {m.measured_pages > 0 ? tn(m.measured_pages, 'mesuré sur {n} page', 'mesuré sur {n} pages') : t('estimation')}
            </small>
          </span>
        </label>
      ))}
      <label className="model-option">
        <input type="radio" name="openai-model" checked={custom} onChange={() => onChange('')} />
        <span className="model-main">
          <strong>{t('Autre modèle')}</strong>
          <small>{t('Pour un modèle plus récent, absent de cette liste. Son prix n’est pas affiché.')}</small>
        </span>
      </label>
      {custom && (
        <TextField
          label={t('Nom exact du modèle, sans espace')}
          value={value}
          onChange={onChange}
          max={80}
          pattern="[A-Za-z0-9._:\/\-]+"
          required
        />
      )}
      <PriceCheck ai={ai} />
    </fieldset>
  )
}

function GeneralForm({ general, ai }: { general: GeneralSettings; ai: AiPrices }) {
  const form = useDraft('general', general)
  const { draft, set } = form
  type NumberKey = { [K in keyof GeneralSettings]: GeneralSettings[K] extends number ? K : never }[keyof GeneralSettings]
  const number = (key: NumberKey) => ({
    value: Number.isNaN(draft[key]) ? null : draft[key],
    onChange: (value: number | null) => set({ [key]: value ?? Number.NaN }),
  })
  const efforts: [GeneralSettings['openai_reasoning_effort'], string][] = [
    ['', t('Réglage du modèle')],
    ['none', t('Aucune')],
    ['low', t('Faible')],
    ['medium', t('Moyenne')],
    ['high', t('Élevée')],
  ]
  // Certains modèles refusent de lire sans réflexion : le choix « Aucune » disparaît alors.
  const needsReasoning = (id: string) => ai.models.some((m) => m.id === id && !m.can_skip_reasoning)
  const chooseModel = (openai_model: string) =>
    set(
      needsReasoning(openai_model) && draft.openai_reasoning_effort === 'none'
        ? { openai_model, openai_reasoning_effort: 'low' }
        : { openai_model },
    )
  return (
    <form className="card settings-sections" onSubmit={form.onSubmit}>
      <section>
        <div>
          <h2 className="card-title">{t('Inscriptions et contact')}</h2>
          <p className="muted small">{t('Qui peut créer un compte, et où vos visiteurs vous écrivent.')}</p>
        </div>
        <div className="settings-fields">
          <div className="wide">
            <Switch
              checked={draft.signup_open}
              onChange={(signup_open) => set({ signup_open })}
              hint={t('Fermées : seuls les comptes existants se connectent.')}
            >
              {t('Inscriptions ouvertes')}
            </Switch>
          </div>
          <TextField
            label={t('E-mail de contact')}
            type="email"
            value={draft.contact_email}
            onChange={(contact_email) => set({ contact_email })}
            max={200}
            required
          />
          <NumberField
            label={t('Inscriptions par heure et par connexion')}
            {...number('signups_per_hour')}
            max={1000}
          />
        </div>
      </section>
      <section>
        <div>
          <h2 className="card-title">{t('Imports et crédits')}</h2>
          <p className="muted small">{t('Taille des bons acceptés et moment où le client est averti.')}</p>
        </div>
        <div className="settings-fields">
          <NumberField label={t('Taille maximale d’un import')} {...number('max_upload_mb')} max={500} unit={t('Mo')} />
          <NumberField label={t('Pages maximales par import')} {...number('max_pages')} max={2000} unit={t('pages')} />
          <NumberField
            label={t('Alerte de crédits bas sous')}
            {...number('low_credit_alert')}
            min={0}
            max={100_000}
            unit={t('crédits')}
          />
        </div>
      </section>
      <section>
        <div>
          <h2 className="card-title">{t('Lecture par l’IA')}</h2>
          <p className="muted small">
            {t('S’applique aux prochains imports de tous les clients. Un modèle inconnu bloque la lecture.')}
          </p>
        </div>
        <div className="settings-fields">
          <ModelPicker ai={ai} value={draft.openai_model} onChange={chooseModel} />
          <label className="field">
            <span>{t('Réflexion du modèle')}</span>
            <select
              value={draft.openai_reasoning_effort}
              onChange={(e) =>
                set({ openai_reasoning_effort: e.target.value as GeneralSettings['openai_reasoning_effort'] })
              }
            >
              {efforts.filter(([value]) => value !== 'none' || !needsReasoning(draft.openai_model)).map(([value, label]) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <NumberField label={t('Pages lues en même temps')} {...number('extraction_concurrency')} max={20} />
        </div>
      </section>
      <SaveBar form={form} />
    </form>
  )
}

/** Services dont les clés secrètes restent dans le fichier du serveur : on n'affiche que leur état. */
function Services({ services }: { services: PlatformSettings['services'] }) {
  const rows: [string, string, boolean][] = [
    [
      t('Paiement en ligne'),
      services.payment === 'stripe'
        ? t('Stripe connecté')
        : services.payment === 'simulated'
          ? t('Simulation (développement)')
          : t('Non configuré'),
      services.payment === 'stripe',
    ],
    [t('Envoi des e-mails'), services.email ? t('Configuré') : t('Non configuré'), services.email],
    [t('Clé OpenAI'), services.ai ? t('Renseignée') : t('Manquante'), services.ai],
  ]
  return (
    <section className="card">
      <h2 className="card-title">{t('Services connectés')}</h2>
      <p className="muted small">
        {t('Les clés secrètes ne s’affichent jamais ici : elles se changent dans le fichier de configuration du serveur.')}
      </p>
      <dl className="figures">
        {rows.map(([label, value, ok]) => (
          <div key={label} className="figure">
            <dt>{label}</dt>
            <dd>
              <span className={`badge ${ok ? 'ok' : 'warn'}`}>
                {ok ? <Check size={13} aria-hidden /> : <CircleAlert size={13} aria-hidden />} {value}
              </span>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  )
}
