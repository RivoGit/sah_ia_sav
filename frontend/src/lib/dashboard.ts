import { useQuery } from '@tanstack/react-query'
import { api } from './api'
import type { ImportStatus } from './imports'

export interface Dashboard {
  shops: number
  imports: number
  todo: {
    reading: number
    to_validate: number
    to_review: number
    to_apply: number
    apply_issues: number
  }
  month: {
    since: string
    imports: number
    pages: number
    orders: number
    total: number
    partial: number
    kept: number
    undetermined: number
    applied: number
  }
  recent: {
    id: string
    filename: string
    shop_name: string | null
    status: ImportStatus
    page_count: number
    orders: number
    pending: number
    applied: number
    created_at: string
  }[]
}

export function useDashboard() {
  return useQuery({
    queryKey: ['dashboard'],
    queryFn: () => api<Dashboard>('/dashboard'),
    staleTime: 0,
    // Se met à jour tout seul pendant qu'un bon est en cours de lecture.
    refetchInterval: (query) => (query.state.data?.todo.reading ? 5000 : false),
  })
}
