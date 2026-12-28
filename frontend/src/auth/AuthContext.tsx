import { useQuery, useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { api, ROLE_LEVEL, SESSION_EXPIRED_EVENT, tokenStore } from '../lib/api'
import type { Me, Role, SignupResult, Token } from '../lib/api'

interface AuthValue {
  me: Me | undefined
  loading: boolean
  isAuthenticated: boolean
  login: (email: string, password: string) => Promise<void>
  signup: (body: { company: string; full_name: string; email: string; password: string }) => Promise<SignupResult>
  refreshMe: () => Promise<void>
  logout: () => void
  switchTenant: (tenantId: string) => Promise<void>
  can: (minimum: Role) => boolean
}

const AuthContext = createContext<AuthValue | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [token, setToken] = useState<string | null>(() => tokenStore.get())

  const meQuery = useQuery({
    queryKey: ['me', token],
    queryFn: () => api<Me>('/auth/me'),
    enabled: !!token,
    retry: false,
    staleTime: 60_000,
  })

  const applyToken = useCallback(
    (value: string | null) => {
      if (value) tokenStore.set(value)
      else tokenStore.clear()
      queryClient.clear()
      setToken(value)
    },
    [queryClient],
  )

  useEffect(() => {
    const onExpired = () => applyToken(null)
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired)
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired)
  }, [applyToken])

  const value = useMemo<AuthValue>(() => {
    const me = meQuery.data
    return {
      me,
      loading: !!token && meQuery.isPending,
      isAuthenticated: !!token && !!me,
      async login(email, password) {
        const res = await api<Token>('/auth/login', {
          method: 'POST',
          body: JSON.stringify({ email, password }),
        })
        applyToken(res.access_token)
      },
      async signup(body) {
        const res = await api<SignupResult>('/auth/signup', { method: 'POST', body: JSON.stringify(body) })
        applyToken(res.access_token)
        return res
      },
      async refreshMe() {
        await meQuery.refetch()
      },
      logout: () => applyToken(null),
      async switchTenant(tenantId) {
        const res = await api<Token>('/auth/switch-tenant', {
          method: 'POST',
          body: JSON.stringify({ tenant_id: tenantId }),
        })
        applyToken(res.access_token)
      },
      can: (minimum) => !!me && ROLE_LEVEL[me.role] >= ROLE_LEVEL[minimum],
    }
  }, [meQuery, token, applyToken])

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth(): AuthValue {
  const ctx = useContext(AuthContext)
  if (!ctx) throw new Error('useAuth doit être utilisé dans AuthProvider')
  return ctx
}
