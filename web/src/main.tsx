import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { Toaster } from 'sonner'
import { ApiError } from '@/api/client'
import { SessionProvider } from '@/auth/session'
import { TooltipProvider } from '@/components/ui/tooltip'
import { applyTheme, currentTheme } from '@/lib/theme'
import { App } from './App'
import './index.css'

applyTheme(currentTheme())

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      // Don't retry what will not change: not signed in, forbidden, not found.
      retry: (count, error) =>
        !(error instanceof ApiError && [401, 403, 404].includes(error.status)) && count < 2,
    },
  },
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <SessionProvider>
          <TooltipProvider>
            <App />
            <Toaster position="bottom-right" richColors closeButton />
          </TooltipProvider>
        </SessionProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
