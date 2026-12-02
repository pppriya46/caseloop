import { Navigate, Route, Routes } from 'react-router-dom'
import { RequireSession } from '@/auth/session'
import { AppShell } from '@/components/layout/app-shell'
import { ComingSoonPage } from '@/pages/coming-soon-page'
import { DashboardPage } from '@/pages/dashboard-page'
import { LoginPage } from '@/pages/login-page'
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
        <Route path="/cases/new" element={<ComingSoonPage title="New application" />} />
        <Route path="/cases/:caseId/:tab?" element={<ComingSoonPage title="Case page" />} />
        <Route path="/styleguide" element={<StyleguidePage />} />
        <Route path="*" element={<NotFoundPage />} />
      </Route>
    </Routes>
  )
}
