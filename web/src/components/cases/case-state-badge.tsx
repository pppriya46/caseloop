import { Badge } from '@/components/ui/badge'
import { CASE_STATE, type CaseState } from '@/lib/status'


export function CaseStateBadge({ state, className }: { state: CaseState; className?: string }) {
  const { label, tone, icon: Icon } = CASE_STATE[state]
  return (
    <Badge tone={tone} className={className}>
      <Icon className="size-3.5" aria-hidden />
      {label}
    </Badge>
  )
}
