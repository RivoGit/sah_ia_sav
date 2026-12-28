import { useEffect, useRef, useState } from 'react'
import { num } from '../i18n'
import { calm } from '../lib/motion'

/** Nombre qui monte jusqu'à sa valeur, puis glisse d'une valeur à l'autre. */
export function CountUp({ value }: { value: number }) {
  const [shown, setShown] = useState(() => (calm() || document.hidden ? value : 0))
  const from = useRef(shown)
  useEffect(() => {
    const start = from.current
    if (start === value) return
    if (calm() || document.hidden) {
      from.current = value
      const now = setTimeout(() => setShown(value))
      return () => clearTimeout(now)
    }
    const begin = performance.now()
    const time = 900
    let frame = 0
    const step = (now: number) => {
      const p = Math.min(1, Math.max(0, (now - begin) / time))
      from.current = Math.round(start + (value - start) * (1 - (1 - p) ** 4))
      setShown(from.current)
      if (p < 1) frame = requestAnimationFrame(step)
    }
    frame = requestAnimationFrame(step)
    // Onglet mis en arrière-plan pendant la montée : la bonne valeur quand même.
    const end = setTimeout(() => {
      from.current = value
      setShown(value)
    }, time + 200)
    return () => {
      cancelAnimationFrame(frame)
      clearTimeout(end)
    }
  }, [value])
  return <>{num(shown)}</>
}

/** Marque manuscrite R ou G, tracée au stylo. */
export function PenMark({ mark, delay = 0 }: { mark: 'R' | 'G'; delay?: number }) {
  return (
    <svg className={`pen ${mark === 'R' ? 'r' : 'g'}`} viewBox="0 0 40 40" role="img" aria-label={mark}>
      <path
        pathLength={1}
        style={{ animationDelay: `${delay}s` }}
        d={
          mark === 'R'
            ? 'M10 35 C11 25 13 15 15 6 C22 1 34 4 30 13 C27 19 19 20 13 20 C20 21 27 28 35 34'
            : 'M31 10 C26 2 11 5 8 19 C6 32 19 37 28 31 C32 28 31 24 30 21 L20 22'
        }
      />
    </svg>
  )
}

/** Décor : des bons de retour lus un à un, marques R et G tracées à la main. */
export function SlipArt() {
  const rows: ['R' | 'G', number][] = [
    ['R', 74],
    ['G', 58],
    ['R', 66],
  ]
  return (
    <div className="slips" aria-hidden>
      <div className="slip far" />
      <div className="slip mid" />
      <div className="slip near">
        <i className="bar title" />
        <i className="bar short" />
        {rows.map(([mark, width], i) => (
          <div key={i} className="slip-row">
            <span>
              <i className="bar" style={{ width: `${width}%` }} />
              <i className="bar thin" style={{ width: `${width - 26}%` }} />
            </span>
            <PenMark mark={mark} delay={0.9 + i * 0.45} />
          </div>
        ))}
        <b className="beam" />
      </div>
    </div>
  )
}
