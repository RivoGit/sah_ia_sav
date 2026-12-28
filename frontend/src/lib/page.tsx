import { use } from 'react'
import type { ComponentType } from 'react'

const loaders: (() => Promise<unknown>)[] = []
const RELOADED = 'sahia.reloaded'

/**
 * Page chargée à la demande. Une fois son fichier reçu, elle s'affiche tout de suite, sans écran d'attente :
 * le fondu entre deux pages reste propre (React.lazy attend toujours un instant).
 */
export function page(load: () => Promise<{ default: ComponentType }>) {
  let Page: ComponentType | null = null
  let pending: Promise<void> | null = null
  const start = () =>
    (pending ??= load().then(
      (module) => {
        Page = module.default
      },
      (error) => {
        pending = null
        // Nouvelle version mise en ligne pendant la visite : l'ancien fichier n'existe plus, on recharge une fois.
        const last = Number(sessionStorage.getItem(RELOADED))
        if (Date.now() - last > 60_000) {
          sessionStorage.setItem(RELOADED, String(Date.now()))
          window.location.reload()
        }
        throw error
      },
    ))
  loaders.push(start)
  return function LoadedPage() {
    if (!Page) use(start())
    return Page && <Page />
  }
}

/** Reçoit les autres pages pendant que l'utilisateur lit la première. */
export function loadPages() {
  const run = () => loaders.forEach((start) => void start().catch(() => {}))
  if ('requestIdleCallback' in window) window.requestIdleCallback(run)
  else setTimeout(run, 1000)
}
