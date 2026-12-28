/** Mouvement de l'interface. Tout s'efface si l'appareil demande moins d'animations. */
export const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

/**
 * Pastille qui glisse vers le choix actif : `<div className="tabs" ref={slide}>`.
 * Mesure l'élément `.on` ou `.active` et donne sa place au CSS (--x, --y, --w, --h).
 */
export function slide(box: HTMLElement | null) {
  if (!box) return
  let last = ''
  const place = () => {
    const on = box.querySelector<HTMLElement>(':scope > .on, :scope > .active')
    const next = on ? [on.offsetLeft, on.offsetTop, on.offsetWidth, on.offsetHeight].join() : ''
    if (next === last) return
    last = next
    box.classList.toggle('has-slide', !!on)
    if (!on) return
    box.style.setProperty('--x', `${on.offsetLeft}px`)
    box.style.setProperty('--y', `${on.offsetTop}px`)
    box.style.setProperty('--w', `${on.offsetWidth}px`)
    box.style.setProperty('--h', `${on.offsetHeight}px`)
    // Premier placement sans glissement, les suivants en douceur.
    requestAnimationFrame(() => box.classList.add('can-slide'))
  }
  place()
  const sizes = new ResizeObserver(place)
  sizes.observe(box)
  const changes = new MutationObserver(place)
  changes.observe(box, { subtree: true, childList: true, characterData: true, attributeFilter: ['class'] })
  void document.fonts?.ready.then(place)
  return () => {
    sizes.disconnect()
    changes.disconnect()
  }
}

const LIT = '.kpi, .plan-card, .shop-item, .start-tile, .bento > *'

/** Lueur douce qui suit la souris sur les cartes : le CSS lit --mx et --my. */
export function followPointer() {
  if (!window.matchMedia('(hover: hover) and (pointer: fine)').matches || calm()) return
  const move = (e: PointerEvent) => {
    const card = (e.target as Element).closest?.<HTMLElement>(LIT)
    if (!card) return
    const box = card.getBoundingClientRect()
    card.style.setProperty('--mx', `${e.clientX - box.left}px`)
    card.style.setProperty('--my', `${e.clientY - box.top}px`)
  }
  document.addEventListener('pointermove', move, { passive: true })
  return () => document.removeEventListener('pointermove', move)
}
