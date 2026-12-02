import { ArrowLeft, ArrowRight, Bot, CheckCircle2, FileDown, FileText, History, ListChecks, ShieldAlert, UserRoundSearch } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, NavLink, useNavigate, useParams } from 'react-router-dom'
import { ApiError } from '@/api/client'
import { useCase, useCases, useTimeline } from '@/api/hooks'
import type { CaseDetail, Task } from '@/api/types'
import { ChecksPanel } from '@/components/case/checks-panel'
import { IssueCard } from '@/components/case/issue-card'
import { MaskedValue } from '@/components/case/masked-value'
import { PdfViewer, type ViewerTarget } from '@/components/case/pdf-viewer'
import { SinceLastVersion } from '@/components/case/since-last-version'
import { ApproveDialog, DraftMessageDialog, RejectDialog } from '@/components/case/task-dialogs'
import { Timeline } from '@/components/case/timeline'
import { UploadDialog } from '@/components/case/upload-dialog'
import { CaseStateBadge } from '@/components/cases/case-state-badge'
import { LoopIcon } from '@/components/layout/logo'
import { Badge } from '@/components/ui/badge'
import { ErrorBoundary } from '@/components/ui/error-boundary'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'
import { Kbd } from '@/components/ui/kbd'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/cn'
import { dateTime, timeAgo } from '@/lib/format'
import { DOC_TYPE, FIELD_LABEL, caseState } from '@/lib/status'
import { NotFoundPage } from './not-found-page'
import { nextNeedingAttention } from './dashboard-page'

const TABS = [
  { id: 'overview', label: 'Issues & checks', icon: ListChecks },
  { id: 'documents', label: 'Documents', icon: FileText },
  { id: 'timeline', label: 'Timeline', icon: History },
  { id: 'form', label: 'Application form', icon: UserRoundSearch },
] as const
type Tab = (typeof TABS)[number]['id']

function stateOf(c: CaseDetail) {
  return caseState({
    job_status: c.latest_job?.status ?? null,
    status: c.status,
    open_issues: c.issues.filter((i) => i.status === 'open').length,
    reviewed_version: c.review?.case_version ?? null,
  })
}

/** A banner when the shown review is not for the current version (or the review failed). */
function ReviewBanner({ c }: { c: CaseDetail }) {
  const job = c.latest_job
  const reviewing = job && (job.status === 'queued' || job.status === 'running')
  if (job?.status === 'dead')
    return (
      <div role="alert" className="flex items-center gap-3 rounded-card bg-danger-soft px-4 py-3 text-sm text-danger-ink">
        <ShieldAlert className="size-5 shrink-0" aria-hidden />
        The AI review of version {job.case_version} failed after {job.failed_attempts} attempts. Please review this version yourself.
      </div>
    )
  if (reviewing)
    return (
      <div role="status" className="flex items-center gap-3 rounded-card bg-warning-soft px-4 py-3 text-sm text-warning-ink">
        <LoopIcon className="size-5 shrink-0" />
        {c.review
          ? <>The results below are for <b>version {c.review.case_version}</b>. Version {job.case_version} is being reviewed now…</>
          : <>The AI is reviewing version {job.case_version}. Results appear here automatically.</>}
      </div>
    )
  if (c.status === 'needs_human')
    return (
      <div role="status" className="flex items-center gap-3 rounded-card bg-warning-soft px-4 py-3 text-sm text-warning-ink">
        <UserRoundSearch className="size-5 shrink-0" aria-hidden />
        The AI couldn't decide every check (for example an unreadable document). A person needs to look.
      </div>
    )
  return null
}

export function CasePage() {
  const { caseId = '', tab: rawTab } = useParams()
  const tab: Tab = (TABS.find((t) => t.id === rawTab)?.id ?? 'overview') as Tab
  const navigate = useNavigate()
  const { data: c, isPending, error } = useCase(caseId)
  const timeline = useTimeline(caseId)
  const cases = useCases()
  const [target, setTarget] = useState<ViewerTarget | null>(null)
  const [active, setActive] = useState(0)
  const [dialog, setDialog] = useState<{ kind: 'approve' | 'reject' | 'draft'; task: Task } | null>(null)
  const cards = useRef<(HTMLElement | null)[]>([])

  const issues = useMemo(
    () => [...(c?.issues ?? [])].sort((a, b) => Number(a.status !== 'open') - Number(b.status !== 'open')),
    [c?.issues],
  )
  const taskFor = (issueId: string) => c?.tasks.find((t) => t.issue_id === issueId)

  // A new review or upload changes the timeline too ("what changed" box, Timeline tab).
  const reviewKey = `${c?.review?.review_id}-${c?.latest_job?.id}-${c?.latest_job?.status}`
  const refetchTimeline = timeline.refetch
  useEffect(() => {
    if (c) void refetchTimeline()
  }, [reviewKey]) // eslint-disable-line react-hooks/exhaustive-deps

  // Show the first open issue's evidence. Until the reviewer picks something
  // themselves, follow new results (e.g. the review finishing after the page opened).
  const [userPicked, setUserPicked] = useState(false)
  const pick = (t: ViewerTarget) => {
    setUserPicked(true)
    setTarget(t)
  }
  const firstEvidence = issues.find((i) => i.status === 'open')?.evidence[0]
  useEffect(() => {
    if (!c || userPicked) return
    if (firstEvidence) setTarget({ documentId: firstEvidence.document_version_id, page: firstEvidence.page, quote: firstEvidence.quote })
    else if (!target && c.documents[0]) setTarget({ documentId: c.documents[0].id, page: 1 })
  }, [c, userPicked, firstEvidence?.document_version_id, firstEvidence?.quote]) // eslint-disable-line react-hooks/exhaustive-deps

  // Keyboard: J/K move between issues, A approve, R reject (opens the dialog).
  useEffect(() => {
    if (tab !== 'overview') return
    const onKey = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement)?.closest('input, textarea, select, [role=dialog]') || e.metaKey || e.ctrlKey || e.altKey || dialog) return
      const k = e.key.toLowerCase()
      if (k === 'j' || k === 'k') {
        e.preventDefault()
        const next = Math.min(Math.max(active + (k === 'j' ? 1 : -1), 0), issues.length - 1)
        setActive(next)
        cards.current[next]?.focus()
        cards.current[next]?.scrollIntoView({ block: 'nearest', behavior: 'smooth' })
        const ev = issues[next]?.evidence[0]
        if (ev) pick({ documentId: ev.document_version_id, page: ev.page, quote: ev.quote })
      } else if (k === 'a' || k === 'r') {
        const task = issues[active] && taskFor(issues[active].id)
        if (task?.status === 'active' && task.approvable) setDialog({ kind: k === 'a' ? 'approve' : 'reject', task })
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (error instanceof ApiError && (error.status === 404 || error.status === 403 || error.status === 422)) return <NotFoundPage />
  if (isPending || !c) {
    return (
      <div className="space-y-5 px-4 py-8 sm:px-8">
        <Skeleton className="h-8 w-72" />
        <Skeleton className="h-14 w-full" />
        <div className="grid gap-5 xl:grid-cols-[1fr_minmax(0,0.9fr)]">
          <Skeleton className="h-96" />
          <Skeleton className="h-96" />
        </div>
      </div>
    )
  }

  const name = String(c.application_fields.full_name || 'Unnamed applicant')
  const openCount = c.issues.filter((i) => i.status === 'open').length
  const next = cases.data ? nextNeedingAttention(cases.data, c.id) : undefined

  return (
    <div className="px-4 py-6 sm:px-8">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <Link to="/cases" className="inline-flex items-center gap-1 text-[13px] text-muted hover:text-ink">
            <ArrowLeft className="size-3.5" aria-hidden />All cases
          </Link>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <h1 className="truncate text-2xl font-semibold tracking-tight">{name}</h1>
            <CaseStateBadge state={stateOf(c)} />
            <Badge tone="accent">v{c.current_version}</Badge>
          </div>
          <p className="mt-1 text-[13px] text-muted">
            {openCount === 0 ? 'No open issues' : `${openCount} open issue${openCount === 1 ? '' : 's'}`}
            {c.review?.finished_at && <> · last reviewed <span title={dateTime(c.review.finished_at)}>{timeAgo(c.review.finished_at)}</span></>}
            {c.review?.model_id && <> · {c.review.model_id.replace(/^models\//, '')}</>}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <UploadDialog caseId={c.id} nextVersion={c.current_version + 1} />
          <Button variant="secondary" onClick={() => navigate(`/cases/${c.id}/report`)}>
            <FileDown className="size-4" aria-hidden />Export summary
          </Button>
          {next && (
            <Button variant="secondary" onClick={() => navigate(`/cases/${next.id}`)}>
              Next needing attention<ArrowRight className="size-4" aria-hidden />
            </Button>
          )}
        </div>
      </div>

      <div className="mt-5 space-y-3">
        <ReviewBanner c={c} />
      </div>

      {/* Tabs (each has its own URL) */}
      <nav aria-label="Case sections" className="mt-5 flex gap-1 overflow-x-auto border-b border-line/70">
        {TABS.map(({ id, label, icon: Icon }) => (
          <NavLink
            key={id}
            to={id === 'overview' ? `/cases/${c.id}` : `/cases/${c.id}/${id}`}
            end
            className={cn(
              '-mb-px inline-flex items-center gap-2 border-b-2 px-3 py-2.5 text-sm font-medium whitespace-nowrap transition-colors',
              tab === id ? 'border-accent text-ink' : 'border-transparent text-muted hover:text-ink',
            )}
          >
            <Icon className="size-4" aria-hidden />{label}
          </NavLink>
        ))}
      </nav>

      {tab === 'overview' && (
        <div className="mt-5 grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_minmax(0,0.95fr)]">
          <div className="space-y-4">
            <SinceLastVersion events={timeline.data ?? []} />
            {issues.length === 0 ? (
              <div className="rounded-card bg-surface shadow-card dark:shadow-none">
                <EmptyState icon={c.review ? CheckCircle2 : Bot} title={c.review ? 'No issues found' : 'Not reviewed yet'}>
                  {c.review ? 'The AI found no problems. Check the list below to see what was verified.' : 'The AI review starts automatically after every upload.'}
                </EmptyState>
              </div>
            ) : (
              issues.map((issue, i) => (
                <IssueCard
                  key={issue.id}
                  ref={(el) => { cards.current[i] = el }}
                  issue={issue}
                  task={taskFor(issue.id)}
                  formValue={c.application_fields[issue.field] != null ? String(c.application_fields[issue.field]) : undefined}
                  active={i === active}
                  onFocus={() => setActive(i)}
                  onEvidence={pick}
                  onApprove={() => { const t = taskFor(issue.id); if (t) setDialog({ kind: 'approve', task: t }) }}
                  onReject={() => { const t = taskFor(issue.id); if (t) setDialog({ kind: 'reject', task: t }) }}
                  onDraft={() => { const t = taskFor(issue.id); if (t) setDialog({ kind: 'draft', task: t }) }}
                />
              ))
            )}
            {c.review && <ChecksPanel checks={c.review.checks} />}
            <p className="text-xs text-faint">
              Shortcuts: <Kbd>J</Kbd> / <Kbd>K</Kbd> next / previous issue · <Kbd>A</Kbd> approve · <Kbd>R</Kbd> reject
            </p>
          </div>
          <div className="overflow-hidden rounded-card bg-surface shadow-card xl:sticky xl:top-6 xl:h-[calc(100dvh-3rem)] dark:shadow-none">
            <ErrorBoundary compact title="The document viewer couldn't load." resetKey={target?.documentId}><PdfViewer documents={c.documents} target={target} onTarget={pick} /></ErrorBoundary>
          </div>
        </div>
      )}

      {tab === 'documents' && (
        <div className="mt-5 grid items-start gap-5 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <ul className="space-y-2">
            {c.documents.map((d) => (
              <li key={d.id}>
                <button
                  type="button"
                  onClick={() => pick({ documentId: d.id, page: 1 })}
                  className={cn('w-full rounded-card bg-surface p-3 text-left shadow-card transition hover:shadow-pop dark:shadow-none', target?.documentId === d.id && 'ring-2 ring-accent/60')}
                >
                  <div className="flex items-center gap-2 text-sm font-medium"><FileText className="size-4 text-accent-ink" aria-hidden />{DOC_TYPE[d.doc_type] ?? d.doc_type}</div>
                  <div className="mt-0.5 truncate text-[13px] text-muted">{d.filename}</div>
                  <div className="mt-1 text-xs text-faint">
                    {d.page_count} page{d.page_count === 1 ? '' : 's'} · {timeAgo(d.uploaded_at)}
                    {d.extract_status !== 'ok' && <span className="ml-1 text-warning-ink">· no readable text</span>}
                  </div>
                </button>
              </li>
            ))}
          </ul>
          <div className="overflow-hidden rounded-card bg-surface shadow-card lg:h-[calc(100dvh-14rem)] dark:shadow-none">
            <ErrorBoundary compact title="The document viewer couldn't load." resetKey={target?.documentId}><PdfViewer documents={c.documents} target={target} onTarget={pick} /></ErrorBoundary>
          </div>
        </div>
      )}

      {tab === 'timeline' && (
        <div className="mt-5 max-w-2xl rounded-card bg-surface shadow-card dark:shadow-none">
          <Timeline events={timeline.data} loading={timeline.isPending} />
        </div>
      )}

      {tab === 'form' && (
        <dl className="mt-5 max-w-2xl divide-y divide-line/60 rounded-card bg-surface px-5 shadow-card dark:shadow-none">
          {Object.entries(c.application_fields).map(([k, v]) => (
            <div key={k} className="grid grid-cols-[10rem_1fr] gap-4 py-3.5 text-sm">
              <dt className="text-muted">{FIELD_LABEL[k] ?? k}</dt>
              <dd>{k === 'id_number' && v ? <MaskedValue value={String(v)} /> : String(v || '—')}</dd>
            </div>
          ))}
        </dl>
      )}

      {dialog?.kind === 'approve' && <ApproveDialog caseId={c.id} task={dialog.task} open onOpenChange={(o) => !o && setDialog(null)} />}
      {dialog?.kind === 'reject' && <RejectDialog caseId={c.id} task={dialog.task} open onOpenChange={(o) => !o && setDialog(null)} />}
      {dialog?.kind === 'draft' && <DraftMessageDialog task={dialog.task} open onOpenChange={(o) => !o && setDialog(null)} />}
    </div>
  )
}
