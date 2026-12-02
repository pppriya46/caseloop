import { CheckCircle2, FileSearch, History, Lock } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { Navigate, useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError } from '@/api/client'
import { useLogin } from '@/api/hooks'
import { useSession } from '@/auth/session'
import { Logo } from '@/components/layout/logo'
import { Button } from '@/components/ui/button'
import { FieldError, Input, Label } from '@/components/ui/input'

const POINTS = [
  { icon: FileSearch, title: 'Evidence on every finding', text: 'Each issue links to the document, page and exact quote.' },
  { icon: History, title: 'Keeps up as documents change', text: 'Corrected uploads are re-checked; resolved issues close themselves.' },
  { icon: CheckCircle2, title: 'You stay in control', text: 'The AI suggests next steps. Only a reviewer can approve them.' },
]

function safeNext(next: string | null) {
  return next && next.startsWith('/') && !next.startsWith('//') ? next : '/cases'
}

export function LoginPage() {
  const { session, signIn } = useSession()
  const [params] = useSearchParams()
  const navigate = useNavigate()
  const login = useLogin()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showReset, setShowReset] = useState(false)
  const next = safeNext(params.get('next'))

  if (session) return <Navigate to={next} replace />

  const onSubmit = (e: FormEvent) => {
    e.preventDefault()
    login.mutate(
      { email, password },
      {
        onSuccess: (result) => {
          signIn(result)
          navigate(next, { replace: true })
        },
      },
    )
  }

  const error =
    login.error instanceof ApiError
      ? login.error.status === 401
        ? 'Wrong email or password.'
        : login.error.message
      : null

  return (
    <div className="grid min-h-dvh lg:grid-cols-[1.05fr_1fr]">
      <section className="relative hidden overflow-hidden bg-[oklch(0.24_0.07_260)] px-14 py-12 text-white lg:flex lg:flex-col">
        <div aria-hidden className="pointer-events-none absolute -top-40 -right-40 size-[34rem] rounded-full bg-[oklch(0.42_0.1_255)] opacity-40 blur-3xl" />
        <div aria-hidden className="pointer-events-none absolute -bottom-48 -left-24 size-[28rem] rounded-full bg-[oklch(0.72_0.11_85)] opacity-20 blur-3xl" />
        <Logo className="relative text-white [&>svg]:text-white" />
        <div className="relative my-auto max-w-md">
          <h1 className="text-[2.1rem] leading-tight font-semibold tracking-tight">
            First-pass KYC review that keeps up with every new document.
          </h1>
          <ul className="mt-10 space-y-6">
            {POINTS.map(({ icon: Icon, title, text }) => (
              <li key={title} className="flex gap-4">
                <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-white/10 ring-1 ring-white/15">
                  <Icon className="size-5" aria-hidden />
                </span>
                <span>
                  <span className="block font-medium">{title}</span>
                  <span className="mt-0.5 block text-sm text-white/70">{text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <p className="relative text-xs text-white/50">Synthetic data only · Semester project</p>
      </section>

      <section className="flex items-center justify-center px-6 py-12">
        <div className="w-full max-w-sm">
          <Logo className="mb-10 lg:hidden" />
          <h2 className="text-2xl font-semibold tracking-tight">Sign in</h2>
          <p className="mt-1.5 text-sm text-muted">Welcome back. Sign in to your reviewer account.</p>

          {params.get('expired') && !error && (
            <div role="status" className="mt-6 flex items-center gap-2 rounded-control border border-warning/40 bg-warning-soft px-3 py-2.5 text-sm text-warning-ink">
              <Lock className="size-4 shrink-0" aria-hidden />
              Your session ended. Please sign in again.
            </div>
          )}

          <form onSubmit={onSubmit} className="mt-8 space-y-5" noValidate>
            <div className="space-y-1.5">
              <Label htmlFor="email">Email</Label>
              <Input
                id="email"
                type="email"
                autoComplete="username"
                autoFocus
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                aria-invalid={!!error}
                placeholder="you@bank.com"
              />
            </div>
            <div className="space-y-1.5">
              <div className="flex items-baseline justify-between">
                <Label htmlFor="password">Password</Label>
                <button
                  type="button"
                  onClick={() => setShowReset((v) => !v)}
                  aria-expanded={showReset}
                  aria-controls="reset-help"
                  className="text-[13px] font-medium text-accent-ink hover:underline"
                >
                  Forgot password?
                </button>
              </div>
              {showReset && (
                <p id="reset-help" className="rounded-control bg-subtle px-3 py-2 text-[13px] text-muted">
                  Ask your administrator to set a new password for you. For security, passwords
                  can't be reset from this page.
                </p>
              )}
              <Input
                id="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                aria-invalid={!!error}
              />
            </div>
            <FieldError>{error}</FieldError>
            <Button type="submit" size="lg" className="w-full" loading={login.isPending} disabled={!email || !password}>
              Sign in
            </Button>
          </form>
          <p className="mt-8 text-center text-xs text-faint">
            Accounts are created by an administrator.
          </p>
        </div>
      </section>
    </div>
  )
}
