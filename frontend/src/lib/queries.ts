import { queryOptions } from '@tanstack/react-query'
import type { QueryClient } from '@tanstack/react-query'
import { api, ROLE_LEVEL } from './api'
import type { Me, Member } from './api'
import type { Billing, Movement, PlatformSettings } from './billing'
import type { TenantsPage } from '../pages/Admin'
import type { Dashboard } from './dashboard'
import type { ImportSearch } from './imports'
import type { Shop } from './shops'

/** Demandes au serveur partagées entre les pages et la préparation du menu : même clé, même adresse. */
export const PAGE_SIZE = 20

export const shopsQuery = queryOptions({ queryKey: ['shops'], queryFn: () => api<Shop[]>('/shops') })
export const membersQuery = queryOptions({ queryKey: ['members'], queryFn: () => api<Member[]>('/members') })
export const dashboardQuery = queryOptions({ queryKey: ['dashboard'], queryFn: () => api<Dashboard>('/dashboard') })
export const billingQuery = queryOptions({ queryKey: ['billing'], queryFn: () => api<Billing>('/billing') })
export const movementsQuery = queryOptions({
  queryKey: ['billing', 'movements'],
  queryFn: () => api<Movement[]>('/billing/movements?limit=100'),
})
export const settingsQuery = queryOptions({
  queryKey: ['admin', 'settings'],
  queryFn: () => api<PlatformSettings>('/admin/settings'),
})
export const tenantsQuery = (q = '', page = 1) =>
  queryOptions({
    queryKey: ['admin', 'tenants', q, page],
    queryFn: () => api<TenantsPage>(`/admin/tenants?${new URLSearchParams({ q, page: String(page) })}`),
  })
export const importsQuery = (query = `page=1&page_size=${PAGE_SIZE}`) =>
  queryOptions({
    queryKey: ['imports', 'search', query],
    queryFn: () => api<ImportSearch>(`/imports/search?${query}`),
  })

/** Reçu depuis moins de 15 s : inutile de redemander avant l'ouverture. */
const FRESH = 15_000

/** Ce que chaque page du menu affiche en premier. */
const PAGES: Record<string, (client: QueryClient, me: Me) => Promise<unknown>[]> = {
  '/': (c) => [c.prefetchQuery({ ...dashboardQuery, staleTime: FRESH })],
  '/imports': (c) => [
    c.prefetchQuery({ ...importsQuery(), staleTime: FRESH }),
    c.prefetchQuery({ ...shopsQuery, staleTime: FRESH }),
  ],
  '/boutiques': (c) => [c.prefetchQuery({ ...shopsQuery, staleTime: FRESH })],
  '/utilisateurs': (c) => [c.prefetchQuery({ ...membersQuery, staleTime: FRESH })],
  '/abonnement': (c, me) => [
    c.prefetchQuery({ ...billingQuery, staleTime: FRESH }),
    ...(ROLE_LEVEL[me.role] >= ROLE_LEVEL.admin ? [c.prefetchQuery({ ...movementsQuery, staleTime: FRESH })] : []),
  ],
  '/plateforme': (c) => [
    c.prefetchQuery({ ...tenantsQuery(), staleTime: FRESH }),
    c.prefetchQuery({ ...settingsQuery, staleTime: FRESH }),
  ],
}
/** Demande à l'avance les données d'une page (souris ou clavier sur son lien). Une erreur se verra à l'ouverture. */
export const preparePage = (client: QueryClient, me: Me, path: string) =>
  Promise.all(PAGES[path]?.(client, me) ?? [])

/** Après la connexion : prépare le menu, une page après l'autre pour ne pas charger le serveur. */
export function prepareMenu(client: QueryClient, me: Me) {
  let stopped = false
  const run = async () => {
    for (const path of Object.keys(PAGES)) {
      if (stopped) return
      if (path !== '/plateforme' || me.user.is_superadmin) await preparePage(client, me, path)
    }
  }
  const timer = setTimeout(() => void run(), 600)
  return () => {
    stopped = true
    clearTimeout(timer)
  }
}
