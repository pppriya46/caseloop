import { useQueryClient } from '@tanstack/react-query'
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { Navigate, useLocation, useNavigate } from 'react-router-dom'
import { SIGNED_OUT_EVENT, loadSession, saveSession, type Session } from '@/api/client'

type Ctx = {
  session: Session | null
  signIn: (s: Session) => void
  signOut: () => void
}

const SessionContext = createContext<Ctx | null>(null)
const MAX_TIMER_MS = 2_147_483_647

export function SessionProvider({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session | null>(() => loadSession())
  const navigate = useNavigate()
  const location = useLocation()
  const qc = useQueryClient()

  const signIn = useCallback((s: Session) => {
    saveSession(s)
    setSession(s)
  }, [])

  const signOut = useCallback(() => {
    saveSession(null)
    setSession(null)
    qc.clear()
    navigate('/login', { replace: true })
  }, [navigate, qc])

  // The API said 401 (expired or revoked): go to sign-in, then come back here.
  useEffect(() => {
    const onSignedOut = () => {
      setSession(null)
      qc.clear()
      const next = location.pathname + location.search
      navigate(`/login?next=${encodeURIComponent(next)}&expired=1`, { replace: true })
    }
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut)
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut)
  }, [location, navigate, qc])

  // Sign out on the client when the token's time is up, even without an API call.
  useEffect(() => {
    if (!session) return
    const ms = session.expires_at * 1000 - Date.now()
    // Browsers fire timers longer than ~24.8 days immediately; such a session simply
    // gets checked again on the next API call (which answers 401 when it has expired).
    if (ms > MAX_TIMER_MS) return
    const timer = window.setTimeout(() => window.dispatchEvent(new Event(SIGNED_OUT_EVENT)), Math.max(ms, 0))
    return () => window.clearTimeout(timer)
  }, [session])

  const value = useMemo(() => ({ session, signIn, signOut }), [session, signIn, signOut])
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>
}

export function useSession() {
  const ctx = useContext(SessionContext)
  if (!ctx) throw new Error('useSession outside SessionProvider')
  return ctx
}

export function RequireSession({ children }: { children: ReactNode }) {
  const { session } = useSession()
  const location = useLocation()
  if (!session) {
    return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />
  }
  return children
}
