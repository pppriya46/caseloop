import { ArrowRight, CheckCircle2, CircleAlert, FileText } from 'lucide-react'
import type { TimelineEvent } from '@/api/types'
import { DOC_TYPE, checkLabel } from '@/lib/status'

const name = checkLabel

/** What the newest review changed compared with the previous version. */
export function SinceLastVersion({ events }: { events: TimelineEvent[] }) {
  const reviews = events.filter((e) => e.event_type === 'review_published')
  const last = reviews[reviews.length - 1]
  if (!last || last.case_version == null || last.case_version < 2) return null
  const p = last.payload as { opened?: string[]; reopened?: string[]; resolved?: string[]; still_open?: string[] }
  const uploads = events.filter((e) => e.event_type === 'document_uploaded' && e.case_version === last.case_version)
  const newIssues = [...(p.opened ?? []), ...(p.reopened ?? [])]
  return (
    <section aria-label="Since last version" className="rounded-card bg-accent-soft/60 p-4">
      <h2 className="flex items-center gap-2 text-sm font-semibold">
        v{last.case_version - 1} <ArrowRight className="size-3.5" aria-hidden /> v{last.case_version}: what changed
      </h2>
      <ul className="mt-2 space-y-1.5 text-sm">
        {uploads.map((u) => (
          <li key={u.id} className="flex items-center gap-2 text-muted">
            <FileText className="size-4 shrink-0" aria-hidden />
            New {DOC_TYPE[String((u.payload as { doc_type?: string }).doc_type)] ?? 'document'}
          </li>
        ))}
        {(p.resolved ?? []).map((i) => (
          <li key={`r-${i}`} className="flex items-center gap-2 text-success-ink"><CheckCircle2 className="size-4 shrink-0" aria-hidden />Resolved: {name(i)}</li>
        ))}
        {newIssues.map((i) => (
          <li key={`n-${i}`} className="flex items-center gap-2 text-danger-ink"><CircleAlert className="size-4 shrink-0" aria-hidden />New problem: {name(i)}</li>
        ))}
        {(p.still_open ?? []).map((i) => (
          <li key={`s-${i}`} className="flex items-center gap-2 text-warning-ink"><CircleAlert className="size-4 shrink-0" aria-hidden />Still open: {name(i)}</li>
        ))}
        {!p.resolved?.length && !newIssues.length && !p.still_open?.length && <li className="text-muted">No change in issues.</li>}
      </ul>
    </section>
  )
}
