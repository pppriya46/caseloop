import { Navigate, Route, Routes } from 'react-router-dom'
import { RequireSession } from '@/auth/session'
import { AppShell } from '@/components/layout/app-shell'
import { CasePage } from '@/pages/case-page'
import { DashboardPage } from '@/pages/dashboard-page'
import { LoginPage } from '@/pages/login-page'
import { NewCasePage } from '@/pages/new-case-page'
import { NotFoundPage } from '@/pages/not-found-page'
import { StyleguidePage } from '@/pages/styleguide-page'

export function App() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        element={
          <RequireSession>
            <AppShell />
          </RequireSession>
        }
      >
        <Route index element={<Navigate to="/cases" replace />} />
        <Route path="/cases" element={<DashboardPage />} />
        <Route path="/cases/new" element={<NewCasePage />} />
        <Route path="/cases/:caseId/:tab?" element={<CasePage />} />
        <Route path="/styleguide" element={<StyleguidePage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}
