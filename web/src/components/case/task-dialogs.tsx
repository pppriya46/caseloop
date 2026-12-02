import { Check, X } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { ApiError } from '@/api/client'
import { useApproveTask, useRejectTask } from '@/api/hooks'
import type { Task } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent } from '@/components/ui/dialog'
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
