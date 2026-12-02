import { Upload } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'
import { useUploadDocuments, type UploadFile } from '@/api/hooks'
import { DropZone } from '@/components/upload/drop-zone'
import { Button } from '@/components/ui/button'
import { Dialog, DialogClose, DialogContent, DialogTrigger } from '@/components/ui/dialog'
import { FieldError } from '@/components/ui/input'

/** Add corrected or new documents: this makes the next case version and starts a review. */
export function UploadDialog({ caseId, nextVersion }: { caseId: string; nextVersion: number }) {
  const [open, setOpen] = useState(false)
  const [files, setFiles] = useState<UploadFile[]>([])
  const upload = useUploadDocuments(caseId)
  return (
    <Dialog open={open} onOpenChange={(o) => { setOpen(o); if (!o) setFiles([]) }}>
      <DialogTrigger asChild>
        <Button variant="secondary"><Upload className="size-4" />Upload document</Button>
      </DialogTrigger>
      <DialogContent
        title={`Upload documents (version ${nextVersion})`}
        description="A new document replaces the earlier one of the same type. The AI reviews the new version automatically."
        className="w-[min(92vw,34rem)]"
      >
        <DropZone files={files} onChange={setFiles} />
        <FieldError>{upload.error?.message}</FieldError>
        <div className="mt-5 flex justify-end gap-2">
          <DialogClose asChild><Button variant="secondary">Cancel</Button></DialogClose>
          <Button
            disabled={!files.length}
            loading={upload.isPending}
            onClick={() => upload.mutate(files, {
              onSuccess: () => {
                toast.success('Uploaded. The AI review starts automatically.')
                setOpen(false)
                setFiles([])
              },
            })}
          >
            Upload
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
