import { FileText, UploadCloud, X } from 'lucide-react'
import { useRef, useState, type DragEvent } from 'react'
import type { UploadFile } from '@/api/hooks'
import { cn } from '@/lib/cn'
import { DOC_TYPE } from '@/lib/status'

export const MAX_FILES = 10
export const MAX_BYTES = 10 * 1024 * 1024

/** A sensible first guess from the file name; the reviewer can change it. */
export function guessDocType(name: string): string {
  const n = name.toLowerCase()
  if (/(licen[cs]e|passport|photo|\bid\b|_id|-id)/.test(n)) return 'photo_id'
  if (/(statement|bank)/.test(n)) return 'bank_statement'
  if (/(bill|utility|electric|water|gas)/.test(n)) return 'utility_bill'
  return 'other'
}

function sizeOf(bytes: number) {
  return bytes < 1024 * 1024 ? `${Math.max(1, Math.round(bytes / 1024))} KB` : `${(bytes / 1024 / 1024).toFixed(1)} MB`
}

/** Drag-and-drop (or browse) PDFs; each file becomes a card with its document type. */
export function DropZone({ files, onChange }: { files: UploadFile[]; onChange: (f: UploadFile[]) => void }) {
  const input = useRef<HTMLInputElement>(null)
  const [over, setOver] = useState(false)
  const [errors, setErrors] = useState<string[]>([])

  const add = (list: FileList | null) => {
    if (!list) return
    const problems: string[] = []
    const next = [...files]
    for (const file of Array.from(list)) {
      if (file.type !== 'application/pdf' && !file.name.toLowerCase().endsWith('.pdf')) problems.push(`${file.name}: only PDF files are accepted.`)
      else if (file.size > MAX_BYTES) problems.push(`${file.name}: larger than 10 MB.`)
      else if (next.length >= MAX_FILES) problems.push(`At most ${MAX_FILES} files per upload.`)
      else next.push({ file, docType: guessDocType(file.name) })
    }
    setErrors([...new Set(problems)])
    onChange(next)
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setOver(false)
    add(e.dataTransfer.files)
  }

  return (
    <div className="space-y-3">
      <div
        role="button"
        tabIndex={0}
        aria-label="Add PDF documents"
        onClick={() => input.current?.click()}
        onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && input.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setOver(true) }}
        onDragLeave={() => setOver(false)}
        onDrop={onDrop}
        className={cn(
          'flex cursor-pointer flex-col items-center justify-center rounded-card border-2 border-dashed px-6 py-10 text-center transition-colors',
          over ? 'border-accent bg-accent-soft' : 'border-line-strong bg-subtle/50 hover:bg-subtle',
        )}
      >
        <UploadCloud className={cn('size-8', over ? 'text-accent-ink' : 'text-faint')} aria-hidden />
        <p className="mt-3 text-sm font-medium">Drop PDFs here, or <span className="text-accent-ink underline underline-offset-4">browse</span></p>
        <p className="mt-1 text-xs text-muted">Photo ID, bank statement, utility bill… · PDF only · up to 10 MB each</p>
        <input ref={input} type="file" accept="application/pdf,.pdf" multiple hidden onChange={(e) => { add(e.target.files); e.target.value = '' }} />
      </div>

      {errors.length > 0 && (
        <ul role="alert" className="space-y-1 text-[13px] text-danger-ink">{errors.map((e) => <li key={e}>{e}</li>)}</ul>
      )}

      {files.length > 0 && (
        <ul className="space-y-2">
          {files.map(({ file, docType }, i) => (
            <li key={`${file.name}-${i}`} className="flex items-center gap-3 rounded-control bg-surface p-3 shadow-card dark:bg-subtle dark:shadow-none">
              <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-accent-soft text-accent-ink"><FileText className="size-4.5" aria-hidden /></span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">{file.name}</span>
                <span className="text-xs text-muted">{sizeOf(file.size)}</span>
              </span>
              <select
                aria-label={`Document type for ${file.name}`}
                value={docType}
                onChange={(e) => onChange(files.map((f, j) => (j === i ? { ...f, docType: e.target.value } : f)))}
                className="h-8 rounded-control bg-subtle px-2 text-[13px] focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
              >
                {Object.entries(DOC_TYPE).map(([v, label]) => <option key={v} value={v}>{label}</option>)}
              </select>
              <button type="button" aria-label={`Remove ${file.name}`} onClick={() => onChange(files.filter((_, j) => j !== i))} className="rounded p-1 text-faint hover:bg-subtle hover:text-danger-ink">
                <X className="size-4" />
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
