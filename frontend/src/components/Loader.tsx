import { t } from '../i18n'

/**
 * Attente : un petit bon que la lumière parcourt, comme à la lecture.
 * Il n'apparaît qu'après une demi-seconde, pour ne pas clignoter sur une page rapide ; `now` : tout de suite.
 */
export default function Loader({ text = t('Chargement…'), now = false }: { text?: string; now?: boolean }) {
  return (
    <div className={`loader ${now ? 'now' : ''}`} role="status">
      <span className="loader-slip" aria-hidden>
        <i />
        <i />
        <i />
        <i />
        <b />
      </span>
      <span className="loader-text">
        {text.replace(/…$/, '')}
        <span className="loader-dots" aria-hidden>
          <i />
          <i />
          <i />
        </span>
      </span>
    </div>
  )
}
