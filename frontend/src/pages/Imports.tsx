import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowDown, ArrowUp, FileImage, Files, FileText, History, UploadCloud, X } from 'lucide-react'
import { useRef, useState } from 'react'
import type { DragEvent, FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useAuth } from '../auth/AuthContext'
import { num, t, tn } from '../i18n'
import { api, ApiError } from '../lib/api'
import { BON_EXTENSIONS, bonFormats, formatSize } from '../lib/imports'
import type { ImportItem } from '../lib/imports'
import type { Shop } from '../lib/shops'
import { useBilling } from '../lib/billing'
import ImportHistory from './ImportHistory'
import ImportList from './ImportList'
import { slide } from '../lib/motion'

export default function Imports() {
  const { me, can } = useAuth()
  const [params, setParams] = useSearchParams()
  const history = params.get('view') === 'history'
  // Sert seulement à savoir s'il faut montrer la grande zone de dépôt (premier bon) ou la compacte.
  const [started, setStarted] = useState(true)

  return (
    <div className="page">
      <header className="page-header">
        <p className="eyebrow">{me?.tenant.name}</p>
        <h1>{t('Imports de bons')}</h1>
      </header>

      <div className="stack-lg">
        {can('agent') && !history && <UploadCard compact={started} />}

        <div className="view-switch" ref={slide} role="tablist">
          <button role="tab" aria-selected={!history} className={history ? '' : 'on'} onClick={() => setParams({})}>
            <Files size={15} strokeWidth={1.6} /> {t('Bons déposés')}
          </button>
          <button
            role="tab"
            aria-selected={history}
            className={history ? 'on' : ''}
            onClick={() => setParams({ view: 'history' })}
          >
            <History size={15} strokeWidth={1.6} /> {t('Historique')}
          </button>
        </div>

        {history ? <ImportHistory /> : <ImportList onLoaded={setStarted} />}
      </div>
    </div>
  )
}

// Formats acceptés (le serveur vérifie le contenu, pas seulement l'extension).
const ACCEPT = ['application/pdf', 'image/*', ...BON_EXTENSIONS].join(',')
const MAX_FILES = 50

function accepted(f: File) {
  const name = f.name.toLowerCase()
  return f.type === 'application/pdf' || f.type.startsWith('image/') || BON_EXTENSIONS.some((ext) => name.endsWith(ext))
}

const byName = (a: File, b: File) => a.name.localeCompare(b.name, undefined, { numeric: true })

function UploadCard({ compact }: { compact: boolean }) {
  const queryClient = useQueryClient()
  const navigate = useNavigate()
  const input = useRef<HTMLInputElement>(null)
  const [files, setFiles] = useState<File[]>([])
  const [shopId, setShopId] = useState('')
  const [force, setForce] = useState(false)
  const [duplicate, setDuplicate] = useState(false)
  const [dragging, setDragging] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [noCredit, setNoCredit] = useState(false)
  const billing = useBilling()
  const limits = billing.data

  const shops = useQuery({
    queryKey: ['shops'],
    queryFn: () => api<Shop[]>('/shops'),
  })
  const activeShops = shops.data?.filter((s) => s.is_active) ?? []
  const selectedShop = shopId || (activeShops.length === 1 ? activeShops[0].id : '')

  const upload = useMutation({
    mutationFn: () => {
      const body = new FormData()
      for (const f of files) body.append('files', f)
      if (selectedShop) body.append('shop_id', selectedShop)
      if (force) body.append('force', 'true')
      return api<ImportItem>('/imports', { method: 'POST', body })
    },
    onSuccess: (item) => {
      void queryClient.invalidateQueries({ queryKey: ['imports'] })
      void queryClient.invalidateQueries({ queryKey: ['billing'] })
      navigate(`/imports/${item.id}`)
    },
    onError: (e) => {
      setDuplicate(e instanceof ApiError && e.status === 409)
      setNoCredit(e instanceof ApiError && e.status === 402)
      setError(e.message)
    },
  })

  /** Ajoute les fichiers choisis à la suite (triés par nom : IMG_0001, IMG_0002…). */
  function pick(list: FileList | null | undefined) {
    setError(null)
    setDuplicate(false)
    setForce(false)
    const picked = Array.from(list ?? [])
    if (picked.length === 0) return
    const refused = picked.filter((f) => !accepted(f))
    if (refused.length) {
      setError(
        t('Format non pris en charge : {files}. Formats acceptés : {formats}.', {
          files: refused.map((f) => f.name).join(', '),
          formats: bonFormats(),
        }),
      )
    }
    const next = [...files, ...picked.filter(accepted).sort(byName)]
    if (next.length > MAX_FILES) setError(t('{n} fichiers au maximum par bon.', { n: MAX_FILES }))
    setFiles(next.slice(0, MAX_FILES))
    if (input.current) input.current.value = ''
  }

  function move(index: number, delta: number) {
    setFiles((current) => {
      const next = [...current]
      const [item] = next.splice(index, 1)
      next.splice(index + delta, 0, item)
      return next
    })
  }

  function onDrop(e: DragEvent) {
    e.preventDefault()
    setDragging(false)
    pick(e.dataTransfer.files)
  }

  const totalSize = files.reduce((sum, f) => sum + f.size, 0)

  function onSubmit(e: FormEvent) {
    e.preventDefault()
    setError(null)
    upload.mutate()
  }

  return (
    <form className="card" onSubmit={onSubmit}>
      <h2 className="card-title">{t('Déposer un bon')}</h2>
      <div
        className={`dropzone ${dragging ? 'over' : ''} ${files.length ? 'has-file' : compact ? 'compact' : ''}`}
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        onClick={() => input.current?.click()}
        role="button"
        tabIndex={0}
        onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && input.current?.click()}
      >
        <input ref={input} type="file" accept={ACCEPT} multiple hidden onChange={(e) => pick(e.target.files)} />
        <UploadCloud size={26} strokeWidth={1.6} />
        <strong>{files.length ? t('Ajouter d’autres fichiers') : t('Glissez le bon ici ou cliquez pour choisir')}</strong>
        <span className="muted small">
          {limits
            ? t('{formats}. Au plus {pages} pages et {mb} Mo au total.', {
                formats: bonFormats(),
                pages: num(limits.max_pages),
                mb: num(limits.max_upload_mb),
              })
            : bonFormats()}
        </span>
      </div>

      {files.length > 0 && (
        <div className="file-list">
          <p className="muted small">
            {files.length > 1
              ? t('{n} fichiers · {size} · assemblés dans cet ordre en un seul bon', { n: files.length, size: formatSize(totalSize) })
              : formatSize(totalSize)}
          </p>
          <ol>
            {files.map((f, i) => (
              <li key={`${f.name}-${f.size}-${f.lastModified}-${i}`}>
                {f.type === 'application/pdf' || f.name.toLowerCase().endsWith('.pdf') ? (
                  <FileText size={16} strokeWidth={1.6} aria-hidden />
                ) : (
                  <FileImage size={16} strokeWidth={1.6} aria-hidden />
                )}
                <span className="file-name">{f.name}</span>
                <span className="muted small">{formatSize(f.size)}</span>
                {files.length > 1 && (
                  <>
                    <button
                      type="button"
                      className="icon-btn"
                      disabled={i === 0}
                      onClick={() => move(i, -1)}
                      aria-label={t('Monter {name}', { name: f.name })}
                    >
                      <ArrowUp size={15} />
                    </button>
                    <button
                      type="button"
                      className="icon-btn"
                      disabled={i === files.length - 1}
                      onClick={() => move(i, 1)}
                      aria-label={t('Descendre {name}', { name: f.name })}
                    >
                      <ArrowDown size={15} />
                    </button>
                  </>
                )}
                <button
                  type="button"
                  className="icon-btn"
                  onClick={() => setFiles(files.filter((_, j) => j !== i))}
                  aria-label={t('Retirer {name}', { name: f.name })}
                >
                  <X size={15} />
                </button>
              </li>
            ))}
          </ol>
        </div>
      )}

      <div className="upload-row">
        <label className="field grow">
          <span>{t('Boutique concernée')}</span>
          <select value={selectedShop} onChange={(e) => setShopId(e.target.value)} required={activeShops.length > 0}>
            {activeShops.length === 0 && <option value="">{t('Aucune boutique (lecture seule du bon)')}</option>}
            {activeShops.length > 1 && <option value="">{t('— Choisir —')}</option>}
            {activeShops.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}
              </option>
            ))}
          </select>
        </label>
        <button className="btn primary" disabled={files.length === 0 || upload.isPending}>
          {upload.isPending ? t('Envoi…') : t('Lancer la lecture')}
        </button>
      </div>
      {billing.data && (
        <p className="muted small credit-note">
          {billing.data.unlimited ? (
            t('Crédits illimités : compte administrateur.')
          ) : (
            <>
              {t('1 crédit par page lue')} · <b>{num(billing.data.balance)}</b>{' '}
              {tn(billing.data.balance, 'crédit disponible.', 'crédits disponibles.')}{' '}
              {t('Les pages non lues sont recréditées.')}
            </>
          )}
        </p>
      )}

      {duplicate && (
        <label className="check">
          <input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} />{' '}
          {t('Importer quand même')}
        </label>
      )}
      {error && (
        <div className="alert error">
          {error} {noCredit && <Link to="/abonnement">{t('Recharger')}</Link>}
        </div>
      )}
    </form>
  )
}
