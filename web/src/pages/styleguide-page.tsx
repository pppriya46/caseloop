import { AlertTriangle, Check, FileText, Plus, X } from 'lucide-react'
import { CaseStateBadge } from '@/components/cases/case-state-badge'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardBody, CardHeader, CardTitle } from '@/components/ui/card'
import { Input, Label } from '@/components/ui/input'
import { Kbd } from '@/components/ui/kbd'
import { Skeleton } from '@/components/ui/skeleton'

/** Development page: every building block on one screen, to judge colours and spacing. */
export function StyleguidePage() {
  return (
    <div className="mx-auto max-w-6xl space-y-6 px-4 py-8 sm:px-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Style guide</h1>
          <p className="mt-1 text-sm text-muted">Every building block in one place, to check colours and spacing (development page).</p>
        </div>
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Buttons</CardTitle></CardHeader>
          <CardBody className="flex flex-wrap gap-3">
            <Button><Plus className="size-4" />New application</Button>
            <Button variant="secondary">Secondary</Button>
            <Button variant="danger"><X className="size-4" />Reject</Button>
            <Button variant="danger-outline">Reject</Button>
            <Button variant="ghost">Ghost</Button>
            <Button loading>Saving</Button>
            <Button disabled>Disabled</Button>
            <Button variant="link">Link button</Button>
          </CardBody>
        </Card>

        <Card>
          <CardHeader><CardTitle>Status</CardTitle></CardHeader>
          <CardBody className="flex flex-wrap gap-2">
            <CaseStateBadge state="attention" />
            <CaseStateBadge state="human" />
            <CaseStateBadge state="reviewing" />
            <CaseStateBadge state="clear" />
            <CaseStateBadge state="waiting" />
            <Badge tone="accent">v2</Badge>
            <Badge tone="outline">AI finding</Badge>
          </CardBody>
        </Card>

        <Card>
          <CardHeader><CardTitle>Form</CardTitle></CardHeader>
          <CardBody className="space-y-4">
            <div className="space-y-1.5">
              <Label htmlFor="sg-name">Full name</Label>
              <Input id="sg-name" defaultValue="Maya Rose Ortiz" />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="sg-bad">Email</Label>
              <Input id="sg-bad" aria-invalid defaultValue="not-an-email" />
            </div>
            <p className="text-sm text-muted">
              Press <Kbd>A</Kbd> to approve, <Kbd>R</Kbd> to reject.
            </p>
          </CardBody>
        </Card>

        <Card>
          <CardHeader><CardTitle>Loading</CardTitle></CardHeader>
          <CardBody className="space-y-3">
            <Skeleton className="h-4 w-2/3" />
            <Skeleton className="h-4 w-1/2" />
            <Skeleton className="h-24 w-full" />
          </CardBody>
        </Card>
      </div>

      <Card className="overflow-hidden">
        <div className="flex">
          <div className="w-1.5 bg-danger" aria-hidden />
          <div className="flex-1 p-5">
            <div className="flex flex-wrap items-center gap-2">
              <AlertTriangle className="size-4 text-danger" aria-hidden />
              <h3 className="font-semibold">Address doesn't match</h3>
              <Badge tone="outline">AI finding</Badge>
            </div>
            <div className="mt-4 grid gap-3 sm:grid-cols-2">
              <div className="rounded-control bg-subtle p-3">
                <div className="text-xs font-medium text-muted uppercase">Form says</div>
                <div className="mt-1 text-sm">1420 Pearl Street, Boulder, CO 80302</div>
              </div>
              <div className="rounded-control bg-danger-soft p-3">
                <div className="text-xs font-medium text-danger-ink uppercase">Document says</div>
                <div className="mt-1 text-sm">2250 Blake St, Denver, CO 80205</div>
              </div>
            </div>
            <p className="mt-3 font-mono text-[13px]">
              <mark className="rounded bg-highlight px-1 text-ink">Mailing address: 2250 Blake St, Denver, CO 80205</mark>
            </p>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <Button variant="secondary" size="sm"><FileText className="size-4" />Bank statement · page 1</Button>
              <span className="ml-auto" />
              <Button variant="danger-outline" size="sm"><X className="size-4" />Reject</Button>
              <Button size="sm"><Check className="size-4" />Approve</Button>
            </div>
          </div>
        </div>
      </Card>
    </div>
  )
}
