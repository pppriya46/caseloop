import * as Menu from '@radix-ui/react-dropdown-menu'
import { Activity, FilePlus2, FolderOpen, LogOut, Moon, PanelLeftClose, PanelLeftOpen, ShieldCheck, Sun } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'
import { useSession } from '@/auth/session'
import { cn } from '@/lib/cn'
import { initials } from '@/lib/format'
import { applyTheme, currentTheme, type Theme } from '@/lib/theme'
import { ErrorBoundary } from '@/components/ui/error-boundary'
import { Tooltip } from '@/components/ui/tooltip'
import { Logo, LoopMark } from './logo'

const SIDEBAR_KEY = 'caseloop.sidebar'

function savedCollapsed() {
  try {
    return localStorage.getItem(SIDEBAR_KEY) === 'collapsed'
  } catch {
    return false
  }
}

function NavItem({ to, icon, children, collapsed = false }: { to: string; icon: ReactNode; children: string; collapsed?: boolean }) {
  const link = (
    <NavLink
      to={to}
      end={to === '/cases'}
      aria-label={collapsed ? children : undefined}
      className={({ isActive }) =>
        cn(
          'flex items-center gap-3 rounded-control py-2 text-sm font-medium transition-colors',
          collapsed ? 'justify-center px-2' : 'px-3',
          isActive ? 'bg-accent-soft text-accent-ink' : 'text-muted hover:bg-subtle hover:text-ink',
        )
      }
    >
      {icon}
      {!collapsed && children}
    </NavLink>
  )
  return collapsed ? <Tooltip content={children}>{link}</Tooltip> : link
}

function AccountMenu({ compact = false, up = !compact }: { compact?: boolean; up?: boolean }) {
  const { session, signOut } = useSession()
  const [theme, setTheme] = useState<Theme>(currentTheme)
  const reviewer = session?.reviewer
  if (!reviewer) return null
  const toggle = () => {
    const next = theme === 'dark' ? 'light' : 'dark'
    applyTheme(next)
    setTheme(next)
  }
  return (
    <Menu.Root>
      <Menu.Trigger
        aria-label="Account"
        className={cn('flex items-center gap-3 rounded-control text-left hover:bg-subtle', compact ? 'p-1' : 'w-full p-2')}
      >
        <span className="grid size-8 shrink-0 place-items-center rounded-full bg-accent-soft text-xs font-semibold text-accent-ink">
          {initials(reviewer.name)}
        </span>
        <span className={cn('min-w-0', compact && 'sr-only')}>
          <span className="block truncate text-sm font-medium">{reviewer.name}</span>
          <span className="block truncate text-xs text-muted">{reviewer.email ?? 'Reviewer'}</span>
        </span>
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Content
          side={up ? 'top' : 'bottom'}
          align={compact && !up ? 'end' : 'start'}
          sideOffset={8}
          className="z-50 min-w-52 rounded-card border border-line bg-surface p-1.5 shadow-pop"
        >
          <Menu.Item onSelect={toggle} className="flex cursor-default items-center gap-2.5 rounded-md px-2.5 py-2 text-sm outline-none data-highlighted:bg-subtle">
            {theme === 'dark' ? <Sun className="size-4" /> : <Moon className="size-4" />}
            {theme === 'dark' ? 'Light mode' : 'Dark mode'}
          </Menu.Item>
          <Menu.Separator className="my-1 h-px bg-line" />
          <Menu.Item onSelect={signOut} className="flex cursor-default items-center gap-2.5 rounded-md px-2.5 py-2 text-sm text-danger-ink outline-none data-highlighted:bg-danger-soft">
            <LogOut className="size-4" />
            Sign out
          </Menu.Item>
        </Menu.Content>
      </Menu.Portal>
    </Menu.Root>
  )
}

export function AppShell() {
  const location = useLocation()
  const [collapsed, setCollapsed] = useState(savedCollapsed)
  const toggleSidebar = () => {
    setCollapsed((c) => {
      try {
        localStorage.setItem(SIDEBAR_KEY, c ? 'open' : 'collapsed')
      } catch {
        /* the choice just won't be remembered */
      }
      return !c
    })
  }
  const ToggleIcon = collapsed ? PanelLeftOpen : PanelLeftClose
  return (
    <div className={cn('min-h-dvh lg:grid', collapsed ? 'lg:grid-cols-[4.5rem_1fr]' : 'lg:grid-cols-[15.5rem_1fr]')}>
      <aside className={cn('sticky top-0 hidden h-dvh flex-col bg-surface py-4 lg:flex', collapsed ? 'items-center px-2' : 'px-3')}>
        <div className={cn('pb-6', collapsed ? 'px-0' : 'px-2')}>
          {collapsed ? <span className="loop-hover"><LoopMark className="size-8 text-accent-ink" /></span> : <Logo />}
        </div>
        <nav className={cn('flex flex-col gap-1', collapsed && 'w-full')} aria-label="Main">
          <NavItem collapsed={collapsed} to="/cases" icon={<FolderOpen className="size-[18px]" />}>Cases</NavItem>
          <NavItem collapsed={collapsed} to="/cases/new" icon={<FilePlus2 className="size-[18px]" />}>New application</NavItem>
          <NavItem collapsed={collapsed} to="/system" icon={<Activity className="size-[18px]" />}>System health</NavItem>
        </nav>
        <div className={cn('mt-auto space-y-3', collapsed && 'flex w-full flex-col items-center')}>
          {collapsed ? (
            <Tooltip content="CaseLoop never approves accounts. AI suggests, a reviewer decides.">
              <span className="grid size-9 place-items-center rounded-control bg-subtle text-accent-ink" tabIndex={0}>
                <ShieldCheck className="size-4" aria-label="CaseLoop never approves accounts" />
              </span>
            </Tooltip>
          ) : (
            <div className="flex gap-2 rounded-control bg-subtle p-3 text-xs leading-relaxed text-muted">
              <ShieldCheck className="mt-0.5 size-4 shrink-0 text-accent-ink" aria-hidden />
              <span>CaseLoop never approves accounts. AI suggests, a reviewer decides.</span>
            </div>
          )}
          <AccountMenu compact={collapsed} up />
          <Tooltip content={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>
            <button
              type="button"
              onClick={toggleSidebar}
              aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
              aria-expanded={!collapsed}
              className={cn('flex items-center gap-2 rounded-control p-2 text-[13px] text-muted hover:bg-subtle hover:text-ink', !collapsed && 'w-full')}
            >
              <ToggleIcon className="size-[18px]" aria-hidden />
              {!collapsed && 'Collapse'}
            </button>
          </Tooltip>
        </div>
      </aside>

      {/* Small screens: a compact top bar instead of the sidebar. */}
      <header className="sticky top-0 z-30 flex items-center justify-between border-b border-line bg-surface/90 px-4 py-3 backdrop-blur lg:hidden">
        <Logo />
        <nav className="flex gap-1" aria-label="Main">
          <NavItem to="/cases" icon={<FolderOpen className="size-4" />}>Cases</NavItem>
          <NavItem to="/cases/new" icon={<FilePlus2 className="size-4" />}>New</NavItem>
          <NavItem to="/system" icon={<Activity className="size-4" />}>Health</NavItem>
          <AccountMenu compact up={false} />
        </nav>
      </header>

      <main className="min-w-0">
        <ErrorBoundary resetKey={location.pathname}>
          <Outlet />
        </ErrorBoundary>
      </main>
    </div>
  )
}
