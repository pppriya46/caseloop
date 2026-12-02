import { Bot, CheckCircle2, CircleAlert, FilePlus2, FolderPlus, RotateCcw, ShieldAlert, ThumbsDown, ThumbsUp, Undo2, UserRoundSearch } from 'lucide-react'
import type { TimelineEvent } from '@/api/types'
import { Skeleton } from '@/components/ui/skeleton'
import { dateTime, timeAgo } from '@/lib/format'
import { DOC_TYPE, checkLabel } from '@/lib/status'

const item = checkLabel

function describe(e: TimelineEvent): { icon: typeof Bot; tone: string; text: string; detail?: string } {
  const p = e.payload as Record<string, unknown>
  switch (e.event_type) {
    case 'case_created': return { icon: FolderPlus, tone: 'text-accent-ink', text: 'Application created' }
    case 'document_uploaded': return { icon: FilePlus2, tone: 'text-accent-ink', text: `${DOC_TYPE[String(p.doc_type)] ?? 'Document'} uploaded`, detail: p.filename ? String(p.filename) : undefined }
    case 'review_published': return { icon: Bot, tone: 'text-accent-ink', text: 'AI review finished' }
    case 'review_outdated': return { icon: RotateCcw, tone: 'text-faint', text: 'Older review skipped: a newer version arrived' }
    case 'review_dead': return { icon: ShieldAlert, tone: 'text-danger', text: 'AI review failed after all retries' }
    case 'issue_opened': return { icon: CircleAlert, tone: 'text-danger', text: `Problem found: ${item(p.checklist_item)}` }
    case 'issue_reopened': return { icon: CircleAlert, tone: 'text-danger', text: `Problem is back: ${item(p.checklist_item)}` }
    case 'issue_resolved': return { icon: CheckCircle2, tone: 'text-success', text: `Resolved: ${item(p.checklist_item)}` }
    case 'task_proposed': return { icon: Bot, tone: 'text-muted', text: 'AI suggested a task', detail: p.text ? String(p.text) : undefined }
    case 'task_withdrawn': return { icon: Undo2, tone: 'text-faint', text: 'Suggested task withdrawn (issue resolved)' }
    case 'task_approved': return { icon: ThumbsUp, tone: 'text-success', text: 'Task approved by reviewer' }
    case 'task_rejected': return { icon: ThumbsDown, tone: 'text-danger', text: 'Task rejected by reviewer', detail: p.reason ? `Reason: ${String(p.reason)}` : undefined }
    case 'case_needs_human': return { icon: UserRoundSearch, tone: 'text-warning', text: 'Needs a human look' }
    default: return { icon: Bot, tone: 'text-muted', text: e.event_type.replace(/_/g, ' ') }
  }
}

export function Timeline({ events, loading }: { events?: TimelineEvent[]; loading: boolean }) {
  if (loading) return <div className="space-y-4 p-5">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-10" />)}</div>
  const list = [...(events ?? [])].reverse()
  return (
    <ol className="relative space-y-1 p-5">
      {list.map((e) => {
        const d = describe(e)
        const Icon = d.icon
        return (
          <li key={e.id} className="relative flex gap-3 pb-4">
            <span aria-hidden className="absolute top-8 bottom-0 left-[15px] w-px bg-line" />
            <span className={`relative grid size-8 shrink-0 place-items-center rounded-full bg-subtle ${d.tone}`}>
              <Icon className="size-4" aria-hidden />
            </span>
            <div className="min-w-0 pt-1">
              <p className="text-sm">
                {d.text}
                {e.case_version != null && <span className="ml-2 text-xs text-faint">v{e.case_version}</span>}
              </p>
              {d.detail && <p className="mt-0.5 text-[13px] text-muted">{d.detail}</p>}
              <time className="text-xs text-faint" dateTime={e.created_at} title={dateTime(e.created_at)}>{timeAgo(e.created_at)}</time>
            </div>
          </li>
        )
      })}
    </ol>
  )
}
