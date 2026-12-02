import { cn } from '@/lib/cn'

/** A grey shimmering placeholder shown while data loads. */
export function Skeleton({ className }: { className?: string }) {
  return <div aria-hidden className={cn('animate-shimmer rounded-md bg-subtle', className)} />
}
