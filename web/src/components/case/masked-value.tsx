import { Eye, EyeOff } from 'lucide-react'
import { useState } from 'react'
import { maskId } from '@/lib/format'

/** ID numbers are hidden by default; the reviewer reveals them on purpose. */
export function MaskedValue({ value }: { value: string }) {
  const [shown, setShown] = useState(false)
  return (
    <span className="inline-flex items-center gap-1.5">
      <span className="font-mono tabular-nums">{shown ? value : maskId(value)}</span>
      <button
        type="button"
        onClick={() => setShown((s) => !s)}
        className="rounded p-0.5 text-faint hover:bg-subtle hover:text-ink"
        aria-label={shown ? 'Hide ID number' : 'Show ID number'}
      >
        {shown ? <EyeOff className="size-3.5" /> : <Eye className="size-3.5" />}
      </button>
    </span>
  )
}
