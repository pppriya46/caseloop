import { cn } from '@/lib/cn'

const LOOP = 'M12 12c-2.2-2.9-3.6-4.2-5.4-4.2a4.2 4.2 0 0 0 0 8.4c1.8 0 3.2-1.3 5.4-4.2s3.6-4.2 5.4-4.2a4.2 4.2 0 0 1 0 8.4c-1.8 0-3.2-1.3-5.4-4.2'

/** A bold C (Case) holding an infinity loop (Loop): a case goes round the review loop until clear.
 *  animate="travel": a segment runs round the loop (used for "AI reviewing"). */
export function LoopMark({ className, animate }: { className?: string; animate?: 'travel' }) {
  return (
    <svg viewBox="0 0 32 32" className={cn(animate === 'travel' && 'loop-travel', className)} fill="none" stroke="currentColor" strokeLinecap="round" aria-hidden>
      <path d="M26 8.5A13 13 0 1 0 26 23.5" strokeWidth="5" />
      <g transform="translate(9 10) scale(.58)" strokeWidth="3.6" strokeLinejoin="round">
        {animate === 'travel' && <path className="loop-track" d={LOOP} />}
        <path className="loop-path" d={LOOP} pathLength={1} />
      </g>
    </svg>
  )
}

/** Just the infinity line, sized like an icon; for "AI reviewing" badges and tiles. */
export function LoopIcon({ className, animate = true }: { className?: string; animate?: boolean }) {
  return (
    <svg viewBox="0 0 24 24" className={cn(animate && 'loop-travel', className)} fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden>
      {animate && <path className="loop-track" d={LOOP} />}
      <path className="loop-path" d={LOOP} pathLength={1} />
    </svg>
  )
}

export function Logo({ className, withName = true }: { className?: string; withName?: boolean }) {
  return (
    <span className={cn('loop-hover inline-flex items-center gap-2.5', className)}>
      <LoopMark className="size-8 shrink-0 text-accent-ink" />
      {withName && (
        <span className="text-[18px] tracking-tight whitespace-nowrap">
          <span className="font-medium">Case</span>
          <span className="font-bold">Loop</span>
        </span>
      )}
    </span>
  )
}
