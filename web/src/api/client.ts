/**
 * Every call to the Python API goes through apiFetch:
 * - adds "Authorization: Bearer <token>" from the current session;
 * - turns error responses into ApiError with the API's message;
 * - on 401 (signed out or expired) clears the session and tells the app,
 *   which sends the reviewer to the sign-in page and back afterwards.
 *
 * The session lives in sessionStorage: it survives a page refresh but not
 * closing the tab, and it is not kept in long-term browser storage.
 */
import type { LoginResult } from './types'

const SESSION_KEY = 'caseloop.session'
export const SIGNED_OUT_EVENT = 'caseloop:signed-out'

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export type Session = LoginResult

export function loadSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY)
    if (!raw) return null
    const session = JSON.parse(raw) as Session
    if (session.expires_at * 1000 <= Date.now()) {
      sessionStorage.removeItem(SESSION_KEY)
      return null
    }
    return session
  } catch {
    return null
  }
}

export function saveSession(session: Session | null) {
  try {
    if (session) sessionStorage.setItem(SESSION_KEY, JSON.stringify(session))
    else sessionStorage.removeItem(SESSION_KEY)
  } catch {
    /* storage unavailable (private mode): the session just won't survive a refresh */
  }
}

export function authHeader(): Record<string, string> {
  const session = loadSession()
  return session ? { Authorization: `Bearer ${session.token}` } : {}
}

function messageOf(body: unknown, status: number): string {
  if (body && typeof body === 'object' && 'detail' in body) {
    const detail = (body as { detail: unknown }).detail
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail) && detail[0]?.msg) return String(detail[0].msg)
  }
  return status >= 500 ? 'The server had a problem. Please try again.' : `Request failed (${status})`
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  for (const [k, v] of Object.entries(authHeader())) headers.set(k, v)
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')

  let response: Response
  try {
    response = await fetch(`/api${path}`, { ...init, headers })
  } catch {
    throw new ApiError(0, 'Cannot reach the server. Check your connection.')
  }

  if (response.status === 401 && !path.startsWith('/auth/')) {
    saveSession(null)
    window.dispatchEvent(new Event(SIGNED_OUT_EVENT))
  }
  if (response.status === 204) return undefined as T
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new ApiError(response.status, messageOf(body, response.status))
  return body as T
}
