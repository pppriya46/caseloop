import { AlertTriangle, Bot, Check, CheckCircle2, FileText, HelpCircle, Mail, X } from 'lucide-react'
import { forwardRef } from 'react'
import type { Issue, Task } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/cn'
import { DOC_TYPE, FIELD_LABEL } from '@/lib/status'
import type { ViewerTarget } from './pdf-viewer'
import { MaskedValue } from './masked-value'

type Props = {
  issue: Issue
  task?: Task
  formValue?: string
  active: boolean
  onFocus: () => void
  onEvidence: (t: ViewerTarget) => void
  onApprove: () => void
  onReject: () => void
  onDraft: () => void
}

const TASK_STATUS: Record<string, { label: string; tone: 'success' | 'neutral' | 'danger' }> = {
  approved: { label: 'Approved', tone: 'success' },
  rejected: { label: 'Rejected', tone: 'danger' },
  withdrawn: { label: 'Withdrawn: issue resolved', tone: 'neutral' },
}

export const IssueCard = forwardRef<HTMLElement, Props>(function IssueCard(
  { issue, task, formValue, active, onFocus, onEvidence, onApprove, onReject, onDraft },
  ref,
) {
  const open = issue.status === 'open'
  const label = FIELD_LABEL[issue.field] ?? issue.description
  const title =
    issue.issue_type === 'missing_document' ? `Missing document: ${issue.field.replace(/_/g, ' ')}`
    : issue.issue_type === 'missing_field' ? `${label} is missing on the form`
    : `${label} doesn't match`
  const quote = issue.evidence[0]
  const fromEvidence = issue.issue_type === 'conflict'

  return (
    <article
      ref={ref}
      tabIndex={-1}
      onFocus={onFocus}
      onClick={onFocus}
      aria-label={title}
      className={cn(
        'relative overflow-hidden rounded-card bg-surface shadow-card transition-shadow focus:outline-none dark:shadow-none',
        active && 'ring-2 ring-accent/60',
        !open && 'opacity-80',
      )}
    >
      <span aria-hidden className={cn('absolute inset-y-0 left-0 w-1', open ? 'bg-danger' : 'bg-success')} />
      <div className="p-5 pl-6">
        <div className="flex flex-wrap items-center gap-2">
          {open ? <AlertTriangle className="size-4 text-danger" aria-hidden /> : <CheckCircle2 className="size-4 text-success" aria-hidden />}
          <h3 className="font-semibold tracking-tight">{title}</h3>
          <Badge tone="outline"><Bot className="size-3" aria-hidden />AI finding</Badge>
          {issue.uncertain && <Badge tone="warning"><HelpCircle className="size-3" aria-hidden />AI unsure</Badge>}
          {!open && (
            <Badge tone="success" className="ml-auto">
              Resolved{issue.resolved_in_version ? ` in v${issue.resolved_in_version}` : ''}
            </Badge>
          )}
        </div>

        {fromEvidence && (
          <div className="mt-4 grid gap-2 sm:grid-cols-2">
            <div className="rounded-control bg-subtle p-3">
              <div className="text-[11px] font-medium tracking-wide text-muted uppercase">Form says</div>
              <div className="mt-1 text-sm">
                {issue.field === 'id_number' && formValue ? <MaskedValue value={formValue} /> : formValue || <span className="text-faint">(empty)</span>}
              </div>
            </div>
            <div className={cn('rounded-control p-3', open ? 'bg-danger-soft' : 'bg-subtle')}>
              <div className={cn('text-[11px] font-medium tracking-wide uppercase', open ? 'text-danger-ink' : 'text-muted')}>Document says</div>
              <div className="mt-1 font-mono text-[13px] leading-snug">{quote?.quote ?? '—'}</div>
            </div>
          </div>
        )}

        {issue.summary && <p className="mt-3 text-sm leading-relaxed text-muted">{issue.summary}</p>}

        {issue.evidence.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-2">
            {issue.evidence.map((e, i) => (
              <Button
                key={i}
                variant="secondary"
                size="sm"
                onClick={(ev) => {
                  ev.stopPropagation()
                  onEvidence({ documentId: e.document_version_id, page: e.page, quote: e.quote })
                }}
              >
                <FileText className="size-4" aria-hidden />
                {DOC_TYPE[e.doc_type] ?? e.doc_type} · page {e.page}{e.ocr && ' · from scan, check the original'}
              </Button>
            ))}
          </div>
        )}

        {task && (
          <div className="mt-4 rounded-control bg-subtle/70 p-3">
            <div className="flex items-center gap-1.5 text-[11px] font-medium tracking-wide text-muted uppercase">
              <Bot className="size-3" aria-hidden />Suggested by AI
            </div>
            <p className="mt-1 text-sm">{task.text}</p>
            <div className="mt-3 flex flex-wrap items-center gap-2">
              {task.status === 'active' ? (
                task.approvable ? (
                  <>
                    <Button size="sm" onClick={(e) => { e.stopPropagation(); onApprove() }}><Check className="size-4" />Approve</Button>
                    <Button size="sm" variant="danger-outline" onClick={(e) => { e.stopPropagation(); onReject() }}><X className="size-4" />Reject</Button>
                  </>
                ) : (
                  <span className="text-[13px] text-muted">Waiting for the newest review before it can be approved.</span>
                )
              ) : (
                <>
                  <Badge tone={TASK_STATUS[task.status]?.tone ?? 'neutral'}>{TASK_STATUS[task.status]?.label ?? task.status}</Badge>
                  {task.status === 'approved' && (
                    <Button size="sm" variant="secondary" onClick={(e) => { e.stopPropagation(); onDraft() }}>
                      <Mail className="size-4" />Draft message
                    </Button>
                  )}
                </>
              )}
            </div>
          </div>
        )}
      </div>
    </article>
  )
})
