import { Navigate, Route, Routes, useLocation, useNavigationType } from 'react-router-dom'
import { useEffect, useLayoutEffect } from 'react'
import type { ReactNode } from 'react'
import { useAuth } from './auth/AuthContext'
import Layout from './components/Layout'
import { followPointer } from './lib/motion'
import Admin from './pages/Admin'
import Billing from './pages/Billing'
import Dashboard from './pages/Dashboard'
import ImportDetail from './pages/ImportDetail'
import Imports from './pages/Imports'
import Landing from './pages/Landing'
import Login from './pages/Login'
import Members from './pages/Members'
import Settings from './pages/Settings'
import ShopDetail from './pages/ShopDetail'
import Shops from './pages/Shops'
import Signup from './pages/Signup'
import SimulatedCheckout from './pages/SimulatedCheckout'
import VerifyEmail from './pages/VerifyEmail'
import Loader from './components/Loader'

function RequireAuth({ children }: { children: ReactNode }) {
  const { isAuthenticated, loading } = useAuth()
  const location = useLocation()
  if (loading) return <div className="splash"><Loader /></div>
  // Visiteur non connecté : page d'accueil publique à la racine, connexion pour les autres pages.
  if (!isAuthenticated && location.pathname === '/') return <Landing />
  if (!isAuthenticated) return <Navigate to="/connexion" replace state={{ from: location }} />
  return children
}

// Hors du composant : changer de langue remonte l'application, sans remonter en haut de page.
let lastPath = window.location.pathname

/** Nouvelle page : on repart du haut (sauf retour arrière, géré par le navigateur). */
function useScrollToTop(pathname: string) {
  const type = useNavigationType()
  // Avant l'affichage : la nouvelle page apparaît déjà en haut.
  useLayoutEffect(() => {
    if (pathname === lastPath) return
    lastPath = pathname
    if (type !== 'POP') window.scrollTo(0, 0)
  }, [pathname, type])
}

export default function App() {
  useScrollToTop(useLocation().pathname)
  useEffect(followPointer, [])
  return (
    <Routes>
      <Route path="/accueil" element={<Landing />} />
      <Route path="/connexion" element={<Login />} />
      <Route path="/inscription" element={<Signup />} />
      <Route path="/verifier-email" element={<VerifyEmail />} />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<Dashboard />} />
        <Route path="imports" element={<Imports />} />
        <Route path="imports/:id" element={<ImportDetail />} />
        <Route path="boutiques" element={<Shops />} />
        <Route path="boutiques/:id" element={<ShopDetail />} />
        <Route path="utilisateurs" element={<Members />} />
        <Route path="parametres" element={<Settings />} />
        <Route path="abonnement" element={<Billing />} />
        <Route path="abonnement/simulation/:id" element={<SimulatedCheckout />} />
        <Route path="plateforme" element={<Admin />} />
      </Route>
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
