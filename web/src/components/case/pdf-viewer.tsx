import { ChevronLeft, ChevronRight, FileWarning, Search } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Document, Page, pdfjs } from 'react-pdf'
import 'react-pdf/dist/Page/AnnotationLayer.css'
import 'react-pdf/dist/Page/TextLayer.css'
import { useDocumentPdf } from '@/api/hooks'
import type { DocumentInfo } from '@/api/types'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { cn } from '@/lib/cn'
import { findQuote, markPiece, type Ranges } from '@/lib/highlight'
import { DOC_TYPE } from '@/lib/status'

pdfjs.GlobalWorkerOptions.workerSrc = new URL('pdfjs-dist/build/pdf.worker.min.mjs', import.meta.url).toString()

export type ViewerTarget = { documentId: string; page: number; quote?: string }

/**
 * The original document, with the evidence quote highlighted on its page.
 * The highlight is found in the PDF's own text layer, so it also works when the
 * quote is split over several text pieces (tables, columns, line breaks).
 */
export function PdfViewer({
  documents,
  target,
  onTarget,
}: {
  documents: DocumentInfo[]
  target: ViewerTarget | null
  onTarget: (t: ViewerTarget) => void
}) {
  const doc = documents.find((d) => d.id === target?.documentId) ?? documents[0]
  const page = target?.documentId === doc?.id ? target.page : 1
  const quote = target?.documentId === doc?.id ? target.quote : undefined
  const pdf = useDocumentPdf(doc?.id)
  const [pages, setPages] = useState(doc?.page_count ?? 1)
  const [width, setWidth] = useState(560)
  const [ranges, setRanges] = useState<Ranges>(new Map())
  const [found, setFound] = useState<boolean | null>(null)
  const frame = useRef<HTMLDivElement>(null)

  // Fit the page to the panel's width.
  useEffect(() => {
    const el = frame.current
    if (!el) return
    const ro = new ResizeObserver(([entry]) => setWidth(Math.max(280, Math.floor(entry!.contentRect.width) - 2)))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  useEffect(() => {
    setRanges(new Map())
    setFound(null)
  }, [doc?.id, page, quote])

  const onText = useCallback(
    ({ items }: { items: unknown[] }) => {
      if (!quote) return
      const pieces = items.map((it) => (typeof it === 'object' && it && 'str' in it ? String((it as { str: string }).str) : ''))
      const r = findQuote(pieces, quote)
      setRanges(r)
      setFound(r.size > 0)
    },
    [quote],
  )
  const textRenderer = useCallback(
    ({ str, itemIndex }: { str: string; itemIndex: number }) => markPiece(str, ranges.get(itemIndex)),
    [ranges],
  )

  // Bring the highlight into view once it is drawn.
  useEffect(() => {
    if (!found) return
    const t = window.setTimeout(() => {
      frame.current?.querySelector('mark.evidence-hit')?.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }, 120)
    return () => window.clearTimeout(t)
  }, [found, ranges])

  const file = useMemo(() => pdf.data ?? null, [pdf.data])
  if (!doc) return <p className="p-6 text-sm text-muted">No documents.</p>
  const go = (p: number) => onTarget({ documentId: doc.id, page: Math.min(Math.max(1, p), pages) })

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex items-center gap-2 border-b border-line/60 px-3 py-2">
        <select
          aria-label="Document"
          value={doc.id}
          onChange={(e) => onTarget({ documentId: e.target.value, page: 1 })}
          className="h-8 max-w-[60%] truncate rounded-control bg-subtle px-2 text-[13px] font-medium focus:outline-none focus-visible:ring-2 focus-visible:ring-accent"
        >
          {documents.map((d) => (
            <option key={d.id} value={d.id}>
              {DOC_TYPE[d.doc_type] ?? d.doc_type} · {d.filename}
            </option>
          ))}
        </select>
        <div className="ml-auto flex items-center gap-1 text-[13px] text-muted">
          <Button variant="ghost" size="icon" aria-label="Previous page" disabled={page <= 1} onClick={() => go(page - 1)}>
            <ChevronLeft className="size-4" />
          </Button>
          <span className="tabular-nums">
            {page} / {pages}
          </span>
          <Button variant="ghost" size="icon" aria-label="Next page" disabled={page >= pages} onClick={() => go(page + 1)}>
            <ChevronRight className="size-4" />
          </Button>
        </div>
      </div>

      {quote && found === false && (
        <div role="status" className="flex items-center gap-2 bg-warning-soft px-3 py-2 text-[13px] text-warning-ink">
          <Search className="size-4 shrink-0" aria-hidden />
          Couldn't highlight the quote on this page; it is shown in the issue card.
        </div>
      )}

      <div ref={frame} className="min-h-0 flex-1 overflow-auto bg-subtle/60 p-3">
        {pdf.isError ? (
          <div className="grid h-full place-items-center text-center text-sm text-muted">
            <div>
              <FileWarning className="mx-auto mb-2 size-6" aria-hidden />
              The document could not be loaded.
            </div>
          </div>
        ) : !file ? (
          <Skeleton className="mx-auto aspect-[8.5/11] w-full max-w-[600px]" />
        ) : (
          <Document
            file={file}
            onLoadSuccess={(d) => setPages(d.numPages)}
            loading={<Skeleton className="mx-auto aspect-[8.5/11] w-full" />}
            error={<p className="p-6 text-sm text-danger-ink">This PDF could not be displayed.</p>}
          >
            <Page
              key={`${doc.id}-${page}`}
              pageNumber={page}
              width={width}
              className={cn('mx-auto overflow-hidden rounded-md shadow-card')}
              onGetTextSuccess={onText}
              customTextRenderer={textRenderer}
              renderAnnotationLayer={false}
              loading={<Skeleton className="mx-auto aspect-[8.5/11] w-full" />}
            />
          </Document>
        )}
      </div>
    </div>
  )
}
