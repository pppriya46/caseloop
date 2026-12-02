import { Activity, AlertTriangle, Bot, Inbox, RefreshCw, ServerCrash, ShieldAlert } from 'lucide-react'
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useSystemStats } from '@/api/hooks'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/cn'
import { timeAgo } from '@/lib/format'

const JOB_LABEL: Record<string, string> = { queued: 'Waiting', running: 'Running', published: 'Published', outdated: 'Outdated (newer version)', dead: 'Failed (gave up)' }
const ERROR_LABEL: Record<string, string> = { model: 'AI model error', timeout: 'Took too long', tools: "Couldn't reach the tools", internal: 'Internal error' }
const QUEUE_LABEL = (name: string) =>
  name.endsWith('.dlq') ? 'Failed jobs (dead-letter)' : name.includes('.retry.') ? `Retry, wait ${name.endsWith('1') ? '5 s' : '30 s'}` : 'Waiting for a worker'
const n = (x: number) => x.toLocaleString('en')

function Panel({ title, children, className }: { title: string; children: ReactNode; className?: string }) {
  return (
    <section className={cn('rounded-card bg-surface p-5 shadow-card dark:shadow-none', className)}>
      <h2 className="font-semibold tracking-tight">{title}</h2>
      <div className="mt-3">{children}</div>
    </section>
  )
}

function Bars({ data, labels, tone = 'bg-accent' }: { data: Record<string, number>; labels: Record<string, string>; tone?: string }) {
  const entries = Object.entries(data).sort((a, b) => b[1] - a[1])
  const max = Math.max(1, ...entries.map(([, v]) => v))
  if (!entries.length) return <p className="text-sm text-muted">Nothing yet.</p>
  return (
    <ul className="space-y-2.5">
      {entries.map(([k, v]) => (
        <li key={k} className="text-sm">
          <div className="flex justify-between"><span>{labels[k] ?? k}</span><span className="tabular-nums text-muted">{n(v)}</span></div>
          <div className="mt-1 h-1.5 rounded-full bg-subtle"><div className={cn('h-full rounded-full', tone)} style={{ width: `${(v / max) * 100}%` }} /></div>
        </li>
      ))}
    </ul>
  )
}

function Tile({ label, value, icon: Icon, tone }: { label: string; value: ReactNode; icon: typeof Activity; tone: string }) {
  return (
    <div className="rounded-card bg-surface p-4 shadow-card dark:shadow-none">
      <div className="flex items-center justify-between text-[13px] text-muted">{label}<Icon className={cn('size-4', tone)} aria-hidden /></div>
      <div className="mt-2 text-[28px] leading-none font-semibold tabular-nums">{value}</div>
    </div>
  )
}

export function SystemPage() {
  const { data, isPending, isError, refetch, isFetching } = useSystemStats()
  if (isError) {
    return <EmptyState icon={ServerCrash} title="Couldn't load system health" action={<Button variant="secondary" onClick={() => refetch()}>Try again</Button>} />
  }
  const waiting = data?.queues.filter((q) => !q.name.endsWith('.dlq')).reduce((s, q) => s + (q.messages ?? 0), 0)
  const dlq = data?.queues.find((q) => q.name.endsWith('.dlq'))?.messages
  const totalTokens = data?.model_usage.reduce((s, m) => s + m.input_tokens + m.output_tokens, 0) ?? 0

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 sm:px-8">
      <div className="flex items-end justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">System health</h1>
          <p className="mt-1 text-sm text-muted">Queue, reviews and AI usage across CaseLoop. Totals only; no applicant data. Updates every 10 seconds.</p>
        </div>
        <Button variant="ghost" size="icon" aria-label="Refresh" onClick={() => refetch()}><RefreshCw className={cn('size-4', isFetching && 'animate-spin')} /></Button>
      </div>

      {data?.queue_error && (
        <div role="alert" className="mt-5 flex items-center gap-2 rounded-card bg-danger-soft px-4 py-3 text-sm text-danger-ink">
          <ServerCrash className="size-4" aria-hidden />{data.queue_error}. Uploads are saved, and their reviews start once it is back.
        </div>
      )}

      <div className="mt-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Tile label="Reviews, last 24 h" icon={Bot} tone="text-accent-ink" value={isPending ? <Skeleton className="h-7 w-12" /> : n(data!.reviews_last_24h)} />
        <Tile label="Failed attempts, 24 h" icon={AlertTriangle} tone="text-warning" value={isPending ? <Skeleton className="h-7 w-12" /> : n(data!.failed_attempts_last_24h)} />
        <Tile label="Waiting in queue" icon={Inbox} tone="text-accent-ink" value={isPending ? <Skeleton className="h-7 w-12" /> : waiting ?? '—'} />
        <Tile label="Failed jobs (dead-letter)" icon={ShieldAlert} tone={dlq ? 'text-danger' : 'text-success'} value={isPending ? <Skeleton className="h-7 w-12" /> : dlq ?? '—'} />
      </div>

      {data && (
        <div className="mt-5 grid gap-5 lg:grid-cols-3">
          <Panel title="Review jobs"><Bars data={data.jobs_by_status} labels={JOB_LABEL} /></Panel>
          <Panel title="Why attempts failed"><Bars data={data.failures_by_category} labels={ERROR_LABEL} tone="bg-warning" /></Panel>
          <Panel title="Queues">
            <ul className="divide-y divide-line/60 text-sm">
              {data.queues.map((q) => (
                <li key={q.name} className="flex items-center justify-between py-2">
                  <span><span className="block">{QUEUE_LABEL(q.name)}</span><span className="font-mono text-[11px] text-faint">{q.name}</span></span>
                  <Badge tone={q.messages == null ? 'neutral' : q.name.endsWith('.dlq') && q.messages > 0 ? 'danger' : 'accent'}>{q.messages ?? '?'}</Badge>
                </li>
              ))}
            </ul>
          </Panel>

          <Panel title="AI usage by model" className="lg:col-span-2">
            {data.model_usage.length === 0 ? <p className="text-sm text-muted">No reviews yet.</p> : (
              <table className="w-full text-sm">
                <thead className="text-left text-xs text-muted uppercase"><tr><th className="py-1.5 font-medium">Model</th><th className="font-medium text-right">Reviews</th><th className="font-medium text-right">Model calls</th><th className="font-medium text-right">Tokens</th><th className="font-medium text-right">Avg time</th></tr></thead>
                <tbody className="divide-y divide-line/60">
                  {data.model_usage.map((m) => (
                    <tr key={m.model_id}>
                      <td className="py-2 font-mono text-[13px]">{m.model_id.replace(/^models\//, '')}</td>
                      <td className="text-right tabular-nums">{n(m.reviews)}</td>
                      <td className="text-right tabular-nums">{n(m.model_calls)}</td>
                      <td className="text-right tabular-nums">{n(m.input_tokens + m.output_tokens)}</td>
                      <td className="text-right tabular-nums">{m.avg_seconds != null ? `${m.avg_seconds.toFixed(1)} s` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
            <p className="mt-3 text-xs text-faint">{n(totalTokens)} tokens in total. Check the provider's price list for cost.</p>
          </Panel>

          <Panel title="Your failed reviews">
            {data.my_failed_reviews.length === 0 ? <p className="text-sm text-muted">None. 🎉</p> : (
              <ul className="space-y-2 text-sm">
                {data.my_failed_reviews.map((f) => (
                  <li key={`${f.case_id}-${f.case_version}`}>
                    <Link to={`/cases/${f.case_id}`} className="font-medium text-accent-ink hover:underline">{f.applicant ?? 'Unnamed'} · v{f.case_version}</Link>
                    <div className="text-xs text-muted">{ERROR_LABEL[f.error_category ?? ''] ?? 'Error'} · {f.failed_attempts} attempts{f.finished_at && ` · ${timeAgo(f.finished_at)}`}</div>
                  </li>
                ))}
              </ul>
            )}
          </Panel>
        </div>
      )}
    </div>
  )
}
