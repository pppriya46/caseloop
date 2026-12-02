import { AlertTriangle, ArrowRight, FolderOpen, Plus, RefreshCw, Search, SearchX } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useCases } from '@/api/hooks'
import type { CaseSummary } from '@/api/types'
import { CaseStateBadge } from '@/components/cases/case-state-badge'
import { LoopIcon } from '@/components/layout/logo'
import { Button } from '@/components/ui/button'
import { Card } from '@/components/ui/card'
import { EmptyState } from '@/components/ui/empty-state'
import { Kbd } from '@/components/ui/kbd'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/cn'
import { dateTime, initials, timeAgo } from '@/lib/format'
import { CASE_STATE, NEEDS_ATTENTION, caseState, type CaseState } from '@/lib/status'

type Filter = 'all' | CaseState
type Sort = 'waiting' | 'newest'

const TILES: { filter: Filter; label: string }[] = [
  { filter: 'attention', label: 'Needs attention' },
  { filter: 'reviewing', label: 'AI reviewing' },
  { filter: 'clear', label: 'All clear' },
  { filter: 'all', label: 'All cases' },
]

function lastActivity(c: CaseSummary) {
  return c.updated_at ?? c.created_at
}

/** The case that has waited longest among those that need a human. */
export function nextNeedingAttention(cases: CaseSummary[], exceptId?: string) {
  return cases
    .filter((c) => c.id !== exceptId && NEEDS_ATTENTION.includes(caseState(c)))
    .sort((a, b) => lastActivity(a).localeCompare(lastActivity(b)))[0]
}

export function DashboardPage() {
  const { data, isPending, isError, refetch, isFetching } = useCases()
  const [params, setParams] = useSearchParams()
  const navigate = useNavigate()
  const search = useRef<HTMLInputElement>(null)
  const [query, setQuery] = useState(params.get('q') ?? '')
  const filter = (params.get('filter') as Filter) || 'all'
  const sort = (params.get('sort') as Sort) || 'waiting'

  const setParam = (key: string, value: string, fallback: string) => {
    const next = new URLSearchParams(params)
    if (value === fallback) next.delete(key)
    else next.set(key, value)
    setParams(next, { replace: true })
  }

  // "/" focuses search, "n" starts a new application (not while typing).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const typing = (e.target as HTMLElement)?.closest('input, textarea, select, [contenteditable]')
      if (typing || e.metaKey || e.ctrlKey || e.altKey) return
      if (e.key === '/') {
        e.preventDefault()
        search.current?.focus()
      } else if (e.key === 'n') {
        navigate('/cases/new')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate])

  const cases = data ?? []
  const counts = useMemo(() => {
    const c: Record<Filter, number> = { all: cases.length, attention: 0, human: 0, reviewing: 0, clear: 0, failed: 0, waiting: 0 }
    for (const item of cases) {
      const state = caseState(item)
      c[NEEDS_ATTENTION.includes(state) ? 'attention' : state] += 1
    }
    return c
  }, [cases])

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase()
    return cases
      .filter((c) => {
        const state = caseState(c)
        if (filter === 'attention' && !NEEDS_ATTENTION.includes(state)) return false
        if (filter !== 'all' && filter !== 'attention' && state !== filter) return false
        return !q || (c.applicant ?? '').toLowerCase().includes(q) || c.id.startsWith(q)
      })
      .sort((a, b) =>
        sort === 'waiting'
          ? lastActivity(a).localeCompare(lastActivity(b))
          : b.created_at.localeCompare(a.created_at),
      )
  }, [cases, filter, query, sort])

  const next = nextNeedingAttention(cases)

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Cases</h1>
          <p className="mt-1 text-sm text-muted">Applications assigned to you, with the AI's first-pass review.</p>
        </div>
        <div className="flex gap-2">
          {next && (
            <Button variant="secondary" onClick={() => navigate(`/cases/${next.id}`)}>
              Next needing attention
              <ArrowRight className="size-4" aria-hidden />
            </Button>
          )}
          <Button onClick={() => navigate('/cases/new')}>
            <Plus className="size-4" aria-hidden />
            New application
          </Button>
        </div>
      </div>

      <div className="mt-7 grid grid-cols-2 gap-3 lg:grid-cols-4">
        {TILES.map(({ filter: f, label }) => {
          const Icon = f === 'all' ? FolderOpen : f === 'attention' ? AlertTriangle
            : f === 'reviewing' ? (p: { className?: string }) => <LoopIcon {...p} animate={counts.reviewing > 0} />
            : CASE_STATE[f as CaseState].icon
          const active = filter === f
          return (
            <button
              key={f}
              type="button"
              onClick={() => setParam('filter', f, 'all')}
              aria-pressed={active}
              className={cn(
                'group rounded-card bg-surface p-4 text-left shadow-card transition-all hover:-translate-y-0.5 hover:shadow-pop dark:shadow-none',
                active && 'ring-2 ring-accent/60',
              )}
            >
              <div className="flex items-center justify-between">
                <span className="text-[13px] font-medium text-muted">{label}</span>
                <Icon
                  className={cn(
                    'size-4',
                    f === 'attention' && 'text-danger',
                    f === 'reviewing' && 'text-warning',
                    f === 'clear' && 'text-success',
                    f === 'all' && 'text-faint',
                  )}
                  aria-hidden
                />
              </div>
              <div className="mt-2 text-[28px] leading-none font-semibold tabular-nums tracking-tight">
                {isPending ? <Skeleton className="h-7 w-10" /> : counts[f]}
              </div>
            </button>
          )
        })}
      </div>

      <Card className="mt-6 overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 border-b border-line/60 px-4 py-3">
          <div className="relative min-w-56 flex-1">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-faint" aria-hidden />
            <input
              ref={search}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setParam('q', e.target.value, '')
              }}
              placeholder="Search applicants"
              aria-label="Search applicants"
              className="h-9 w-full rounded-control border border-line bg-canvas pr-10 pl-9 text-sm placeholder:text-faint focus:border-accent focus:ring-3 focus:ring-accent/15 focus:outline-none"
            />
            <span className="absolute top-1/2 right-2.5 -translate-y-1/2"><Kbd>/</Kbd></span>
          </div>
          <label className="flex items-center gap-2 text-sm text-muted">
            Sort
            <select
              value={sort}
              onChange={(e) => setParam('sort', e.target.value, 'waiting')}
              className="h-9 rounded-control border border-line bg-surface px-2.5 text-sm text-ink focus:border-accent focus:outline-none"
            >
              <option value="waiting">Waiting longest</option>
              <option value="newest">Newest first</option>
            </select>
          </label>
          <Button variant="ghost" size="icon" onClick={() => refetch()} aria-label="Refresh">
            <RefreshCw className={cn('size-4', isFetching && 'animate-spin')} aria-hidden />
          </Button>
        </div>

        {isError ? (
          <EmptyState icon={SearchX} title="Couldn't load cases" action={<Button variant="secondary" onClick={() => refetch()}>Try again</Button>}>
            Check that the CaseLoop API is running.
          </EmptyState>
        ) : isPending ? (
          <div className="divide-y divide-line">
            {Array.from({ length: 5 }, (_, i) => (
              <div key={i} className="flex items-center gap-4 px-5 py-4">
                <Skeleton className="size-9 rounded-full" />
                <Skeleton className="h-4 w-48" />
                <Skeleton className="ml-auto h-5 w-28 rounded-full" />
              </div>
            ))}
          </div>
        ) : cases.length === 0 ? (
          <EmptyState
            icon={FolderOpen}
            title="No cases yet"
            action={<Button onClick={() => navigate('/cases/new')}><Plus className="size-4" />New application</Button>}
          >
            Create an application and upload its documents. The AI reviews it automatically.
          </EmptyState>
        ) : rows.length === 0 ? (
          <EmptyState icon={SearchX} title="No matching cases">
            Try another search or filter.
          </EmptyState>
        ) : (
          <table className="w-full text-sm">
            <thead className="bg-subtle/60 text-left text-xs font-medium tracking-wide text-muted uppercase">
              <tr>
                <th className="px-5 py-2.5 font-medium">Applicant</th>
                <th className="px-3 py-2.5 font-medium">Status</th>
                <th className="hidden px-3 py-2.5 font-medium sm:table-cell">Version</th>
                <th className="hidden px-3 py-2.5 text-right font-medium md:table-cell">Open issues</th>
                <th className="px-5 py-2.5 text-right font-medium">Last activity</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((c) => {
                const state = caseState(c)
                const behind = c.reviewed_version != null && c.reviewed_version !== c.current_version
                return (
                  <tr key={c.id} className="group cursor-pointer transition-colors hover:bg-subtle/70" onClick={() => navigate(`/cases/${c.id}`)}>
                    <td className="px-5 py-3.5">
                      <Link to={`/cases/${c.id}`} className="flex items-center gap-3 focus-visible:outline-offset-4" onClick={(e) => e.stopPropagation()}>
                        <span className="grid size-9 shrink-0 place-items-center rounded-full bg-accent-soft text-xs font-semibold text-accent-ink">
                          {initials(c.applicant ?? '?')}
                        </span>
                        <span className="min-w-0">
                          <span className="block truncate font-medium text-ink">{c.applicant ?? 'Unnamed applicant'}</span>
                          <span className="block font-mono text-[11px] text-faint">{c.id.slice(0, 8)}</span>
                        </span>
                      </Link>
                    </td>
                    <td className="px-3 py-3.5">
                      <CaseStateBadge state={state} />
                    </td>
                    <td className="hidden px-3 py-3.5 text-muted sm:table-cell">
                      v{c.current_version}
                      {behind && <span className="ml-1.5 text-xs text-warning-ink">(reviewed v{c.reviewed_version})</span>}
                    </td>
                    <td className="hidden px-3 py-3.5 text-right tabular-nums md:table-cell">
                      {c.open_issues > 0 ? <span className="font-semibold text-danger-ink">{c.open_issues}</span> : <span className="text-faint">0</span>}
                    </td>
                    <td className="px-5 py-3.5 text-right text-muted" title={dateTime(lastActivity(c))}>
                      {timeAgo(lastActivity(c))}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </Card>
      <p className="mt-4 text-xs text-faint">
        Shortcuts: <Kbd>/</Kbd> search · <Kbd>n</Kbd> new application
      </p>
    </div>
  )
}
