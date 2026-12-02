import { Compass } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { Button } from '@/components/ui/button'
import { EmptyState } from '@/components/ui/empty-state'

export function NotFoundPage() {
  const navigate = useNavigate()
  return (
    <div className="grid min-h-[70dvh] place-items-center">
      <EmptyState icon={Compass} title="Page not found" action={<Button onClick={() => navigate('/cases')}>Go to cases</Button>}>
        The link may be old, or the case may belong to another reviewer.
      </EmptyState>
    </div>
  )
}
