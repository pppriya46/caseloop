import { Hammer } from 'lucide-react'
import { EmptyState } from '@/components/ui/empty-state'

export function ComingSoonPage({ title }: { title: string }) {
  return (
    <div className="grid min-h-[70dvh] place-items-center">
      <EmptyState icon={Hammer} title={title}>Being built next.</EmptyState>
    </div>
  )
}
