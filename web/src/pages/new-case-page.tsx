import { ArrowLeft, ArrowRight, Check } from 'lucide-react'
import { useState, type FormEvent, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import { toast } from 'sonner'
import { useCreateCase, type UploadFile } from '@/api/hooks'
import { DropZone } from '@/components/upload/drop-zone'
import { Button } from '@/components/ui/button'
import { FieldError, Input, Label } from '@/components/ui/input'
import { cn } from '@/lib/cn'
import { DOC_TYPE } from '@/lib/status'

const STEPS = ['Applicant', 'Address', 'Documents'] as const

type Form = {
  full_name: string
  date_of_birth: string
  id_number: string
  street: string
  city: string
  state: string
  zip: string
}

const EMPTY: Form = { full_name: '', date_of_birth: '', id_number: '', street: '', city: '', state: '', zip: '' }

type Errors = Partial<Record<keyof Form | 'files', string>>

function ageOn(dob: string, today = new Date()) {
  const d = new Date(`${dob}T00:00:00`)
  let age = today.getFullYear() - d.getFullYear()
  const m = today.getMonth() - d.getMonth()
  if (m < 0 || (m === 0 && today.getDate() < d.getDate())) age -= 1
  return age
}

/** Required fields and formats, per step. Empty object = step is valid. */
export function validateStep(step: number, f: Form, files: UploadFile[] = [], today = new Date()): Errors {
  const e: Errors = {}
  if (step === 0) {
    if (!f.full_name.trim()) e.full_name = 'Enter the full legal name.'
    else if (f.full_name.trim().split(/\s+/).length < 2) e.full_name = 'Enter at least a first and a last name.'
    if (!f.date_of_birth) e.date_of_birth = 'Enter the date of birth.'
    else if (new Date(`${f.date_of_birth}T00:00:00`) > today) e.date_of_birth = 'The date of birth is in the future.'
    else if (ageOn(f.date_of_birth, today) < 18) e.date_of_birth = 'The applicant must be at least 18.'
    if (!f.id_number.trim()) e.id_number = 'Enter the government ID number.'
    else if (!/^[A-Za-z0-9][A-Za-z0-9 -]{2,18}[A-Za-z0-9]$/.test(f.id_number.trim())) e.id_number = 'Use 4–20 letters or digits (dashes and spaces allowed).'
  }
  if (step === 1) {
    if (!f.street.trim()) e.street = 'Enter the street address.'
    if (!f.city.trim()) e.city = 'Enter the city.'
    if (!f.state.trim()) e.state = 'Enter the state.'
    else if (!/^[A-Za-z]{2}$/.test(f.state.trim())) e.state = 'Use the 2-letter code, e.g. CO.'
    if (!f.zip.trim()) e.zip = 'Enter the ZIP code.'
    else if (!/^\d{5}(-\d{4})?$/.test(f.zip.trim())) e.zip = 'Use 5 digits, or ZIP+4 like 80302-1234.'
  }
  if (step === 2) {
    const hasId = files.some((x) => x.docType === 'photo_id')
    const hasProof = files.some((x) => x.docType === 'bank_statement' || x.docType === 'utility_bill')
    if (!hasId && !hasProof) e.files = 'Add a photo ID and a proof of address (bank statement or utility bill).'
    else if (!hasId) e.files = 'Add a photo ID.'
    else if (!hasProof) e.files = 'Add a proof of address (bank statement or utility bill).'
  }
  return e
}

/** "1420 Pearl Street, Boulder, CO 80302": one line, as the checklist compares it. */
export function joinAddress(f: Pick<Form, 'street' | 'city' | 'state' | 'zip'>) {
  const tail = [f.state.trim().toUpperCase(), f.zip.trim()].filter(Boolean).join(' ')
  return [f.street.trim(), f.city.trim(), tail].filter(Boolean).join(', ')
}

function Field({ id, label, hint, error, children }: { id: string; label: string; hint?: string; error?: string; children: ReactNode }) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>
        {label}
        <span className="ml-0.5 text-danger" aria-hidden>*</span>
      </Label>
      {children}
      {error ? <p id={`${id}-error`} className="text-xs text-danger-ink">{error}</p> : hint && <p className="text-xs text-muted">{hint}</p>}
    </div>
  )
}

export function NewCasePage() {
  const navigate = useNavigate()
  const create = useCreateCase()
  const [step, setStep] = useState(0)
  const [form, setForm] = useState<Form>(EMPTY)
  const [files, setFiles] = useState<UploadFile[]>([])
  const [errors, setErrors] = useState<Errors>({})
  const set = (k: keyof Form) => (e: { target: { value: string } }) => {
    setForm((f) => ({ ...f, [k]: e.target.value }))
    setErrors(({ [k]: _gone, ...rest }) => rest)
  }
  const inv = (k: keyof Form) => ({ 'aria-invalid': !!errors[k], 'aria-describedby': errors[k] ? `${k}-error` : undefined, 'aria-required': true })
  const changeFiles = (f: UploadFile[]) => {
    setFiles(f)
    setErrors(({ files: _gone, ...rest }) => rest)
  }

  const submit = (e: FormEvent) => {
    e.preventDefault()
    const found = validateStep(step, form, files)
    setErrors(found)
    if (Object.keys(found).length) {
      const first = Object.keys(found)[0]
      document.getElementById(first === 'date_of_birth' ? 'dob' : first === 'files' ? 'files-error' : first)?.focus()
      return
    }
    if (step < STEPS.length - 1) return setStep(step + 1)
    create.mutate(
      {
        fields: {
          full_name: form.full_name.trim(),
          date_of_birth: form.date_of_birth,
          address: joinAddress(form),
          id_number: form.id_number.trim(),
        },
        files,
      },
      {
        onSuccess: (r) => {
          toast.success('Application created. The AI review has started.')
          navigate(`/cases/${r.case_id}`)
        },
      },
    )
  }

  return (
    <div className="mx-auto max-w-3xl px-4 py-8 sm:px-8">
      <h1 className="text-2xl font-semibold tracking-tight">New application</h1>
      <p className="mt-1 text-sm text-muted">Enter the applicant's details and upload their documents. The AI review starts automatically.</p>

      <ol className="mt-7 grid grid-cols-3 gap-2" aria-label="Steps">
        {STEPS.map((label, i) => (
          <li key={label}>
            <button
              type="button"
              onClick={() => i < step && setStep(i)}
              disabled={i > step}
              aria-current={i === step ? 'step' : undefined}
              className="w-full text-left disabled:cursor-default"
            >
              <span className={cn('block h-1.5 rounded-full transition-colors', i <= step ? 'bg-accent' : 'bg-line')} />
              <span className={cn('mt-2 flex items-center gap-1.5 text-[13px] font-medium', i === step ? 'text-ink' : 'text-muted')}>
                {i < step ? <Check className="size-3.5 text-success" aria-hidden /> : <span className="tabular-nums">{i + 1}.</span>}
                {label}
              </span>
            </button>
          </li>
        ))}
      </ol>

      <form onSubmit={submit} className="mt-6 rounded-card bg-surface p-6 shadow-card dark:shadow-none" noValidate>
        {step === 0 && (
          <div className="grid gap-5 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <Field id="full_name" label="Full legal name" hint="As on the photo ID, e.g. Maya Rose Ortiz" error={errors.full_name}>
                <Input id="full_name" autoFocus value={form.full_name} onChange={set('full_name')} autoComplete="off" {...inv('full_name')} />
              </Field>
            </div>
            <Field id="dob" label="Date of birth" error={errors.date_of_birth}>
              <Input id="dob" type="date" max={new Date().toISOString().slice(0, 10)} value={form.date_of_birth} onChange={set('date_of_birth')} {...inv('date_of_birth')} aria-describedby={errors.date_of_birth ? 'dob-error' : undefined} />
            </Field>
            <Field id="id_number" label="Government ID number" hint="Driver licence, state ID or passport number" error={errors.id_number}>
              <Input id="id_number" value={form.id_number} onChange={set('id_number')} autoComplete="off" inputMode="text" {...inv('id_number')} />
            </Field>
          </div>
        )}

        {step === 1 && (
          <div className="grid gap-5 sm:grid-cols-6">
            <div className="sm:col-span-6">
              <Field id="street" label="Street address" hint="Number, street and apartment, e.g. 1420 Pearl Street Apt 2" error={errors.street}>
                <Input id="street" autoFocus value={form.street} onChange={set('street')} autoComplete="off" {...inv('street')} />
              </Field>
            </div>
            <div className="sm:col-span-3"><Field id="city" label="City" error={errors.city}><Input id="city" value={form.city} onChange={set('city')} {...inv('city')} /></Field></div>
            <div className="sm:col-span-1"><Field id="state" label="State" error={errors.state}><Input id="state" maxLength={2} placeholder="CO" value={form.state} onChange={set('state')} className="uppercase" {...inv('state')} /></Field></div>
            <div className="sm:col-span-2"><Field id="zip" label="ZIP code" error={errors.zip}><Input id="zip" inputMode="numeric" maxLength={10} value={form.zip} onChange={set('zip')} {...inv('zip')} /></Field></div>
            {joinAddress(form) && (
              <p className="text-[13px] text-muted sm:col-span-6">Will be checked as: <span className="font-medium text-ink">{joinAddress(form)}</span></p>
            )}
          </div>
        )}

        {step === 2 && (
          <div className="space-y-5">
            <div>
              <p className="mb-2 text-[13px] font-medium">
                Documents<span className="ml-0.5 text-danger" aria-hidden>*</span>
                <span className="ml-2 font-normal text-muted">A photo ID and a proof of address are required.</span>
              </p>
              <div className={cn('rounded-card', errors.files && 'ring-2 ring-danger/70')}>
                <DropZone files={files} onChange={changeFiles} />
              </div>
              {errors.files && <p id="files-error" tabIndex={-1} role="alert" className="mt-2 text-xs text-danger-ink">{errors.files}</p>}
            </div>
            <div className="rounded-control bg-subtle p-4 text-sm">
              <h2 className="font-medium">Summary</h2>
              <dl className="mt-2 grid grid-cols-[8rem_1fr] gap-x-4 gap-y-1 text-[13px]">
                <dt className="text-muted">Name</dt><dd>{form.full_name || '—'}</dd>
                <dt className="text-muted">Date of birth</dt><dd>{form.date_of_birth || '—'}</dd>
                <dt className="text-muted">ID number</dt><dd>{form.id_number || '—'}</dd>
                <dt className="text-muted">Address</dt><dd>{joinAddress(form) || '—'}</dd>
                <dt className="text-muted">Documents</dt><dd>{files.length ? files.map((f) => DOC_TYPE[f.docType]).join(', ') : '—'}</dd>
              </dl>
            </div>
            <FieldError>{create.error?.message}</FieldError>
          </div>
        )}

        <p className="mt-6 text-xs text-muted"><span className="text-danger">*</span> Required</p>
        <div className="mt-3 flex items-center justify-between border-t border-line/60 pt-5">
          {step > 0 ? (
            <Button type="button" variant="ghost" onClick={() => setStep(step - 1)}><ArrowLeft className="size-4" />Back</Button>
          ) : (
            <Button type="button" variant="ghost" onClick={() => navigate('/cases')}>Cancel</Button>
          )}
          {step < STEPS.length - 1 ? (
            <Button type="submit">Continue<ArrowRight className="size-4" /></Button>
          ) : (
            <Button type="submit" loading={create.isPending}>
              Create and start review
            </Button>
          )}
        </div>
      </form>
    </div>
  )
}
