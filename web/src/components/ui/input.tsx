import { forwardRef, type InputHTMLAttributes, type LabelHTMLAttributes } from 'react'
import { cn } from '@/lib/cn'

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(
  function Input({ className, ...props }, ref) {
    return (
      <input
        ref={ref}
        className={cn(
          'h-10 w-full rounded-control border border-line-strong bg-surface px-3 text-sm text-ink ' +
            'placeholder:text-faint shadow-xs transition-colors ' +
            'focus:border-accent focus:ring-3 focus:ring-accent/15 focus:outline-none ' +
            'aria-[invalid=true]:border-danger aria-[invalid=true]:ring-danger/15',
          className,
        )}
        {...props}
      />
    )
  },
)

export function Label({ className, ...props }: LabelHTMLAttributes<HTMLLabelElement>) {
  return <label className={cn('text-[13px] font-medium text-ink', className)} {...props} />
}

export function FieldError({ children }: { children?: string | null }) {
  if (!children) return null
  return (
    <p role="alert" className="text-[13px] text-danger-ink">
      {children}
    </p>
  )
}
