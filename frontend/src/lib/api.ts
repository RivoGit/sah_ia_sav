import { getLang, t } from '../i18n'

const TOKEN_KEY = 'sahia.token'

export const tokenStore = {
  get: () => localStorage.getItem(TOKEN_KEY),
  set: (token: string) => localStorage.setItem(TOKEN_KEY, token),
  clear: () => localStorage.removeItem(TOKEN_KEY),
}

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** Émis quand le serveur refuse le jeton : l'application renvoie vers la connexion. */
export const SESSION_EXPIRED_EVENT = 'sahia:session-expired'

function errorMessage(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown })?.detail
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail) && detail.length > 0) {
    return detail.map((d: { msg?: string }) => d.msg ?? '').filter(Boolean).join(' · ')
  }
  return status >= 500 ? t('Erreur du serveur, réessayez plus tard.') : t('Erreur {status}', { status })
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers)
  const token = tokenStore.get()
  if (token) headers.set('Authorization', `Bearer ${token}`)
  // Le serveur répond dans la langue de l'interface (messages d'erreur, explications des décisions).
  headers.set('Accept-Language', getLang())
  if (options.body && !(options.body instanceof FormData)) {
    headers.set('Content-Type', 'application/json')
  }

  let response: Response
  try {
    response = await fetch(`/api/v1${path}`, { ...options, headers })
  } catch {
    throw new ApiError(0, t('Serveur injoignable. Le backend est-il démarré ?'))
  }

  if (response.status === 204) return undefined as T
  const body = await response.json().catch(() => null)
  if (!response.ok) {
    if (response.status === 401 && token) {
      tokenStore.clear()
      window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT))
    }
    throw new ApiError(response.status, errorMessage(body, response.status))
  }
  return body as T
}

export type Role = 'owner' | 'admin' | 'agent' | 'viewer'

const ROLE_LABELS: Record<Role, string> = {
  owner: 'Propriétaire',
  admin: 'Administrateur',
  agent: 'Agent SAV',
  viewer: 'Lecture seule',
}

/** Nom du rôle dans la langue de l'interface. */
export function roleLabel(role: Role): string {
  return t(ROLE_LABELS[role])
}

export const ROLE_LEVEL: Record<Role, number> = { viewer: 0, agent: 1, admin: 2, owner: 3 }

export interface Tenant {
  id: string
  name: string
  slug: string
}

export interface User {
  id: string
  email: string
  full_name: string
  is_active: boolean
  is_superadmin: boolean
  last_login_at: string | null
  email_verified_at: string | null
}

export interface Me {
  user: User
  tenant: Tenant
  role: Role
  memberships: { tenant: Tenant; role: Role }[]
}

export interface Member {
  user_id: string
  email: string
  full_name: string
  role: Role
  is_active: boolean
  last_login_at: string | null
  created_at: string
  all_shops: boolean
  shop_ids: string[]
  /** False until the email address is confirmed (by its link, or approved by the platform admin). */
  email_verified: boolean
}

export interface Token {
  access_token: string
  expires_in: number
}

export interface SignupResult extends Token {
  verify_url: string | null
}
