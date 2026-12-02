import { ChevronDown } from 'lucide-react'
import type { Check } from '@/api/types'
import { Badge } from '@/components/ui/badge'
import { CHECK_RESULT } from '@/lib/status'

const ORDER = ['issue', 'not_checked', 'clear', 'not_applicable']
const ICON_COLOUR: Record<string, string> = { success: 'text-success', danger: 'text-danger', warning: 'text-warning', neutral: 'text-faint', accent: 'text-accent-ink' }

/** Every checklist item with its result; passed checks show the AI's note too. */
export function ChecksPanel({ checks }: { checks: Check[] }) {
  const sorted = [...checks].sort((a, b) => ORDER.indexOf(a.result) - ORDER.indexOf(b.result))
  const passed = checks.filter((c) => c.result === 'clear').length
  return (
    <section aria-labelledby="checks-title" className="rounded-card bg-surface p-5 shadow-card dark:shadow-none">
      <div className="flex items-center justify-between">
        <h2 id="checks-title" className="font-semibold tracking-tight">Checklist</h2>
        <span className="text-[13px] text-muted">{passed} of {checks.length} passed</span>
      </div>
      <ul className="mt-3 divide-y divide-line/60">
        {sorted.map((c) => {
          const r = CHECK_RESULT[c.result] ?? CHECK_RESULT.not_checked!
          const Icon = r.icon
          return (
            <li key={c.checklist_item}>
              <details className="group py-2.5">
                <summary className="flex cursor-pointer list-none items-center gap-3 text-sm">
                  <Icon className={`size-4 shrink-0 ${ICON_COLOUR[r.tone]}`} aria-hidden />
                  <span className="flex-1">{c.description}</span>
                  <Badge tone={r.tone}>{r.label}</Badge>
                  <ChevronDown className="size-4 text-faint transition-transform group-open:rotate-180" aria-hidden />
                </summary>
                <p className="mt-1.5 pl-7 text-[13px] text-muted">
                  {c.note || (c.result === 'clear' ? 'Matches the documents.' : 'No note.')}
                </p>
              </details>
            </li>
          )
        })}
      </ul>
    </section>
  )
}
