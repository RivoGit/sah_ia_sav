/**
 * Traduction de l'interface (français / anglais).
 *
 * Le texte français sert de clé : `t('Tableau de bord')` renvoie « Dashboard » en anglais, et le texte d'origine
 * si aucune traduction n'existe (signalé dans la console en développement). Variables : `t('{n} page(s)', { n })`.
 *
 * La langue choisie est gardée dans le navigateur ; par défaut, celle du navigateur (français sinon anglais).
 * Elle est envoyée au serveur (en-tête Accept-Language), qui traduit aussi ses propres messages.
 */
import { useQueryClient } from '@tanstack/react-query'
import { createContext, Fragment, useCallback, useContext, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { EN } from './en'
import { slide } from '../lib/motion'

export type Lang = 'fr' | 'en'

export const LANGS: { code: Lang; label: string; short: string }[] = [
  { code: 'fr', label: 'Français', short: 'FR' },
  { code: 'en', label: 'English', short: 'EN' },
]

const STORAGE_KEY = 'sahia.lang'

function initialLang(): Lang {
  const stored = localStorage.getItem(STORAGE_KEY)
  if (stored === 'fr' || stored === 'en') return stored
  return navigator.language.toLowerCase().startsWith('fr') ? 'fr' : 'en'
}

let current: Lang = initialLang()
document.documentElement.lang = current

const missing = new Set<string>()

/** Langue en cours (aussi utilisable hors des composants : appels au serveur, formats). */
export function getLang(): Lang {
  return current
}

/** Locale pour les dates et les nombres. */
export function locale(): string {
  return current === 'en' ? 'en-GB' : 'fr-FR'
}

/** Traduit un texte français dans la langue en cours, puis remplace les {variables}. */
export function t(fr: string, vars?: Record<string, string | number>): string {
  let text = fr
  if (current === 'en') {
    const en = EN[fr]
    if (en !== undefined) text = en
    else if (import.meta.env.DEV && !missing.has(fr)) {
      missing.add(fr)
      console.warn(`[i18n] traduction anglaise manquante : ${JSON.stringify(fr)}`)
    }
  }
  if (!vars) return text
  return text.replace(/\{(\w+)\}/g, (all, name: string) => (name in vars ? String(vars[name]) : all))
}

/**
 * Texte au singulier ou au pluriel selon `n` (français : 0 et 1 au singulier ; anglais : 1 seulement).
 * `{n}` est remplacé par le nombre formaté. Ex. tn(3, '{n} page lue', '{n} pages lues').
 */
export function tn(n: number, one: string, many: string, vars?: Record<string, string | number>): string {
  const singular = current === 'en' ? n === 1 : Math.abs(n) < 2
  return t(singular ? one : many, { n: num(n), ...vars })
}

/** Nombre au format de la langue en cours (1 234 / 1,234). */
export function num(value: number): string {
  return value.toLocaleString(locale())
}

/** Date courte (12 mars 2026 / 12 Mar 2026). */
export function date(value: string | Date | null, style: 'medium' | 'short' = 'medium'): string {
  return value ? new Date(value).toLocaleDateString(locale(), { dateStyle: style }) : '—'
}

/** Date et heure (12/03/2026 14:05). */
export function dateTime(value: string | Date | null): string {
  return value ? new Date(value).toLocaleString(locale(), { dateStyle: 'short', timeStyle: 'short' }) : '—'
}

/** Table { clé: { label, … } } dont les `label` sont traduits à la lecture. */
export function labels<K extends string, V extends { label: string }>(map: Record<K, V>): Record<K, V> {
  const out = {} as Record<K, V>
  for (const k of Object.keys(map) as K[]) {
    Object.defineProperty(out, k, { enumerable: true, get: () => ({ ...map[k], label: t(map[k].label) }) })
  }
  return out
}

/** Table { clé: texte } dont les textes sont traduits à la lecture. */
export function texts<K extends string>(map: Record<K, string>): Record<K, string> {
  const out = {} as Record<K, string>
  for (const k of Object.keys(map) as K[]) {
    Object.defineProperty(out, k, { enumerable: true, get: () => t(map[k]) })
  }
  return out
}

interface LangValue {
  lang: Lang
  setLang: (lang: Lang) => void
}

const LangContext = createContext<LangValue | null>(null)

export function I18nProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [lang, setState] = useState<Lang>(current)

  const setLang = useCallback(
    (next: Lang) => {
      if (next === current) return
      current = next
      localStorage.setItem(STORAGE_KEY, next)
      document.documentElement.lang = next
      setState(next)
      // Les messages du serveur déjà chargés sont dans l'ancienne langue : on les redemande.
      void queryClient.invalidateQueries()
    },
    [queryClient],
  )

  const value = useMemo(() => ({ lang, setLang }), [lang, setLang])
  // `key` : tout l'écran est redessiné dans la nouvelle langue (les textes sont traduits au rendu).
  return (
    <LangContext.Provider value={value}>
      <Fragment key={lang}>{children}</Fragment>
    </LangContext.Provider>
  )
}

// eslint-disable-next-line react-refresh/only-export-components
export function useLang(): LangValue {
  const ctx = useContext(LangContext)
  if (!ctx) throw new Error('useLang doit être utilisé dans I18nProvider')
  return ctx
}

/** Bouton FR / EN. */
export function LangSwitch({ className = '' }: { className?: string }) {
  const { lang, setLang } = useLang()
  return (
    <div className={`lang-switch ${className}`} ref={slide} role="group" aria-label={t('Langue')}>
      {LANGS.map((l) => (
        <button
          key={l.code}
          type="button"
          className={l.code === lang ? 'on' : ''}
          aria-pressed={l.code === lang}
          title={l.label}
          onClick={() => setLang(l.code)}
        >
          {l.short}
        </button>
      ))}
    </div>
  )
}
