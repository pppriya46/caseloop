import { Check, Copy, RefreshCw, X } from 'lucide-react'
import { useEffect, useState } from 'react'
import { toast } from 'sonner'
import { ApiError } from '@/api/client'
import { useApproveTask, useDraftMessage, useRejectTask } from '@/api/hooks'
import type { Task } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/cn'

const REASONS = ['The AI is wrong here', 'Not needed for this case', 'Already handled']

function explain(error: unknown) {
  if (error instanceof ApiError && error.status === 409)
    return 'This task changed in the meantime (for example a newer review). The page is refreshed.'
  return error instanceof Error ? error.message : 'Something went wrong.'
}

export function ApproveDialog({ caseId, task, open, onOpenChange }: { caseId: string; task: Task; open: boolean; onOpenChange: (o: boolean) => void }) {
  const approve = useApproveTask(caseId)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Approve this task?" description="It is recorded with your name in the case timeline.">
        <p className="rounded-control bg-subtle p-3 text-sm">{task.text}</p>
        <div className="mt-5 flex justify-end gap-2">
          <DialogClose asChild><Button variant="secondary">Cancel</Button></DialogClose>
          <Button
            loading={approve.isPending}
            onClick={() =>
              approve.mutate(task.id, {
                onSuccess: () => {
                  toast.success('Task approved')
                  onOpenChange(false)
                },
                onError: (e) => {
                  toast.error(explain(e))
                  onOpenChange(false)
                },
              })
            }
          >
            <Check className="size-4" />Approve
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

export function RejectDialog({ caseId, task, open, onOpenChange }: { caseId: string; task: Task; open: boolean; onOpenChange: (o: boolean) => void }) {
  const reject = useRejectTask(caseId)
  const [choice, setChoice] = useState<string>(REASONS[0]!)
  const [note, setNote] = useState('')
  const reason = [choice, note.trim()].filter(Boolean).join(': ')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Reject this task?" description="Tell us why. The reason goes into the case timeline.">
        <fieldset className="space-y-2">
          <legend className="sr-only">Reason</legend>
          {REASONS.map((r) => (
            <label key={r} className={cn('flex cursor-pointer items-center gap-2.5 rounded-control px-3 py-2 text-sm', choice === r ? 'bg-accent-soft text-accent-ink' : 'hover:bg-subtle')}>
              <input type="radio" name="reason" value={r} checked={choice === r} onChange={() => setChoice(r)} className="accent-[var(--color-accent)]" />
              {r}
            </label>
          ))}
        </fieldset>
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          maxLength={400}
          rows={2}
          placeholder="Add a note (optional)"
          aria-label="Note"
          className="mt-3 w-full resize-none rounded-control bg-subtle p-3 text-sm placeholder:text-faint focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        />
        <div className="mt-5 flex justify-end gap-2">
          <DialogClose asChild><Button variant="secondary">Cancel</Button></DialogClose>
          <Button
            variant="danger"
            loading={reject.isPending}
            onClick={() =>
              reject.mutate({ taskId: task.id, reason }, {
                onSuccess: () => {
                  toast.success('Task rejected')
                  onOpenChange(false)
                },
                onError: (e) => {
                  toast.error(explain(e))
                  onOpenChange(false)
                },
              })
            }
          >
            <X className="size-4" />Reject
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}

/** "Draft message": the AI writes a first draft for the applicant; the reviewer edits,
 * copies and sends it themselves. CaseLoop never sends or stores it. */
export function DraftMessageDialog({ task, open, onOpenChange }: { task: Task; open: boolean; onOpenChange: (o: boolean) => void }) {
  const draft = useDraftMessage()
  const [text, setText] = useState('')
  const run = () => draft.mutate(task.id, { onSuccess: (d) => setText(d.text) })
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (open) run() }, [open, task.id])

  async function copy() {
    try {
      await navigator.clipboard.writeText(text)
      toast.success('Copied. Paste it into your email to the applicant.')
    } catch {
      toast.error('Could not copy. Select the text and copy it yourself.')
    }
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        className="w-[min(92vw,36rem)]"
        title="Message to the applicant"
        description="An AI draft based on this issue. Check and edit it before sending; CaseLoop does not send it."
      >
        {draft.isPending ? (
          <div className="space-y-2" aria-label="Drafting">
            <Skeleton className="h-4 w-2/5" />
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-11/12" />
            <Skeleton className="h-4 w-4/5" />
            <Skeleton className="h-4 w-1/3" />
          </div>
        ) : draft.isError ? (
          <p role="alert" className="rounded-control bg-danger-soft p-3 text-sm text-danger-ink">
            {draft.error instanceof Error ? draft.error.message : 'The draft could not be written.'}
          </p>
        ) : (
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={11}
            aria-label="Draft message"
            className="w-full resize-y rounded-control bg-subtle p-3 text-sm leading-relaxed focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
          />
        )}
        <div className="mt-5 flex justify-end gap-2">
          <Button variant="ghost" onClick={run} disabled={draft.isPending}><RefreshCw className="size-4" />Draft again</Button>
          <DialogClose asChild><Button variant="secondary">Close</Button></DialogClose>
          <Button onClick={copy} disabled={draft.isPending || !text.trim()}><Copy className="size-4" />Copy</Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
