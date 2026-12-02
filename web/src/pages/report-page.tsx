import { ArrowLeft, Printer } from 'lucide-react'
import { Link, useParams } from 'react-router-dom'
import { useCase, useTimeline } from '@/api/hooks'
import { useSession } from '@/auth/session'
import { Logo } from '@/components/layout/logo'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { dateTime, maskId } from '@/lib/format'
import { CHECK_RESULT, DOC_TYPE, FIELD_LABEL, checkLabel } from '@/lib/status'
import { NotFoundPage } from './not-found-page'

const TASK: Record<string, string> = { active: 'Open', approved: 'Approved', rejected: 'Rejected', withdrawn: 'Withdrawn (issue resolved)' }

/** A printable one-page summary of a case: open it, then "Save as PDF" in the print dialog. */
export function ReportPage() {
  const { caseId = '' } = useParams()
  const { data: c, isPending, isError } = useCase(caseId)
  const timeline = useTimeline(caseId)
  const { session } = useSession()
  if (isError) return <NotFoundPage />
  if (isPending || !c) return <div className="mx-auto max-w-3xl space-y-4 p-10"><Skeleton className="h-8 w-60" /><Skeleton className="h-96" /></div>

  const open = c.issues.filter((i) => i.status === 'open')
  const resolved = c.issues.filter((i) => i.status !== 'open')
  const decisions = (timeline.data ?? []).filter((e) => ['task_approved', 'task_rejected'].includes(e.event_type))
  const section = 'mt-7 break-inside-avoid'
  const h2 = 'border-b border-line pb-1.5 text-[13px] font-semibold tracking-wide text-muted uppercase'

  return (
    <div className="min-h-dvh bg-canvas print:bg-white">
      <div className="sticky top-0 z-10 flex items-center justify-between border-b border-line/60 bg-surface/90 px-6 py-3 backdrop-blur print:hidden">
        <Link to={`/cases/${c.id}`} className="inline-flex items-center gap-1.5 text-sm text-muted hover:text-ink"><ArrowLeft className="size-4" />Back to case</Link>
        <Button onClick={() => window.print()}><Printer className="size-4" />Print / Save as PDF</Button>
      </div>

      <article className="mx-auto my-8 max-w-3xl rounded-card bg-surface p-10 text-[14px] shadow-card print:my-0 print:max-w-none print:p-0 print:shadow-none">
        <header className="flex items-start justify-between">
          <div>
            <Logo />
            <h1 className="mt-5 text-2xl font-semibold tracking-tight">Case summary: {String(c.application_fields.full_name || 'Unnamed applicant')}</h1>
            <p className="mt-1 text-muted">
              Version {c.current_version} · {open.length} open issue{open.length === 1 ? '' : 's'}
              {c.review && ` · reviewed version ${c.review.case_version}${c.review.model_id ? ` by ${c.review.model_id.replace(/^models\//, '')}` : ''}`}
            </p>
          </div>
          <div className="text-right text-xs text-muted">
            <div>Generated {dateTime(new Date().toISOString())}</div>
            {session && <div>by {session.reviewer.name}</div>}
            <div className="font-mono">{c.id}</div>
          </div>
        </header>

        <section className={section}>
          <h2 className={h2}>Application</h2>
          <dl className="mt-3 grid grid-cols-[10rem_1fr] gap-y-1.5">
            {Object.entries(c.application_fields).map(([k, v]) => (
              <div key={k} className="contents"><dt className="text-muted">{FIELD_LABEL[k] ?? k}</dt><dd>{k === 'id_number' && v ? maskId(String(v)) : String(v || '—')}</dd></div>
            ))}
          </dl>
        </section>

        <section className={section}>
          <h2 className={h2}>Documents</h2>
          <ul className="mt-3 space-y-1">
            {c.documents.map((d) => <li key={d.id}>{DOC_TYPE[d.doc_type] ?? d.doc_type}: {d.filename} ({d.page_count} p.)</li>)}
          </ul>
        </section>

        <section className={section}>
          <h2 className={h2}>Open issues</h2>
          {open.length === 0 ? <p className="mt-3 text-muted">None.</p> : open.map((i) => (
            <div key={i.id} className="mt-3 break-inside-avoid rounded-control border border-line p-3">
              <p className="font-medium">{checkLabel(i.checklist_item)}{i.uncertain && ' (AI unsure)'}</p>
              {i.summary && <p className="mt-1 text-muted">{i.summary}</p>}
              {i.evidence.map((e, k) => (
                <p key={k} className="mt-1.5 text-[13px]"><span className="text-muted">{DOC_TYPE[e.doc_type] ?? e.doc_type}, page {e.page}:</span> <span className="font-mono">"{e.quote}"</span></p>
              ))}
              {c.tasks.filter((t) => t.issue_id === i.id).map((t) => <p key={t.id} className="mt-1.5 text-[13px]">Task ({TASK[t.status] ?? t.status}): {t.text}</p>)}
            </div>
          ))}
        </section>

        {resolved.length > 0 && (
          <section className={section}>
            <h2 className={h2}>Resolved issues</h2>
            <ul className="mt-3 space-y-1">{resolved.map((i) => <li key={i.id}>{checkLabel(i.checklist_item)}: resolved in version {i.resolved_in_version ?? '?'}</li>)}</ul>
          </section>
        )}

        {c.review && (
          <section className={section}>
            <h2 className={h2}>Checklist</h2>
            <table className="mt-3 w-full">
              <tbody>
                {c.review.checks.map((k) => (
                  <tr key={k.checklist_item} className="border-b border-line/50 last:border-0">
                    <td className="py-1.5 pr-4">{k.description}</td>
                    <td className="py-1.5 text-right font-medium whitespace-nowrap">{CHECK_RESULT[k.result]?.label ?? k.result}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        {decisions.length > 0 && (
          <section className={section}>
            <h2 className={h2}>Reviewer decisions</h2>
            <ul className="mt-3 space-y-1">
              {decisions.map((e) => {
                const p = e.payload as { text?: string; reason?: string }
                return <li key={e.id}>{dateTime(e.created_at)}: {e.event_type === 'task_approved' ? 'Approved' : 'Rejected'} "{p.text}"{p.reason ? `; reason: ${p.reason}` : ''}</li>
              })}
            </ul>
          </section>
        )}

        <footer className="mt-10 border-t border-line pt-3 text-xs text-muted">
          First-pass review by AI; every decision was made by a reviewer. CaseLoop never approves accounts. Synthetic data, semester project.
        </footer>
      </article>
    </div>
  )
}
