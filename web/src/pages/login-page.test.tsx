import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { SessionProvider } from '@/auth/session'
import { LoginPage } from './login-page'

function renderLogin(path = '/login') {
  const qc = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[path]}>
        <SessionProvider>
          <Routes>
            <Route path="/login" element={<LoginPage />} />
            <Route path="/cases/:id" element={<p>case page</p>} />
            <Route path="/cases" element={<p>dashboard</p>} />
          </Routes>
        </SessionProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

function mockFetch(status: number, body: unknown) {
  return vi.spyOn(globalThis, 'fetch').mockResolvedValue(
    new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }),
  )
}

afterEach(() => {
  vi.restoreAllMocks()
  sessionStorage.clear()
})

describe('LoginPage', () => {
  it('shows a plain message for a wrong password', async () => {
    mockFetch(401, { detail: 'wrong email or password' })
    renderLogin()
    await userEvent.type(screen.getByLabelText('Email'), 'a@b.co')
    await userEvent.type(screen.getByLabelText('Password'), 'nope')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Wrong email or password.')
  })

  it('signs in and returns to the page the reviewer came from', async () => {
    const fetch = mockFetch(200, {
      token: 's1.x.9999999999.sig', expires_at: 9_999_999_999,
      reviewer: { id: 'r1', name: 'Priya', email: 'p@b.co' },
    })
    renderLogin('/login?next=%2Fcases%2Fabc')
    await userEvent.type(screen.getByLabelText('Email'), 'p@b.co')
    await userEvent.type(screen.getByLabelText('Password'), 'long enough')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('case page')).toBeInTheDocument()
    expect(fetch).toHaveBeenCalledWith('/api/auth/login', expect.objectContaining({ method: 'POST' }))
    expect(sessionStorage.getItem('caseloop.session')).toContain('s1.x')
  })

  it('explains how to reset a forgotten password', async () => {
    renderLogin()
    await userEvent.click(screen.getByRole('button', { name: 'Forgot password?' }))
    expect(screen.getByText(/Ask your administrator/)).toBeInTheDocument()
  })

  it('never redirects to another site after sign-in', async () => {
    mockFetch(200, { token: 't', expires_at: 9_999_999_999, reviewer: { id: 'r', name: 'P', email: null } })
    renderLogin('/login?next=%2F%2Fevil.example')
    await userEvent.type(screen.getByLabelText('Email'), 'p@b.co')
    await userEvent.type(screen.getByLabelText('Password'), 'long enough')
    await userEvent.click(screen.getByRole('button', { name: 'Sign in' }))
    expect(await screen.findByText('dashboard')).toBeInTheDocument()
  })
})
