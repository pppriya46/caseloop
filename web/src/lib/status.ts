import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  CircleSlash,
  ShieldAlert,
  UserRoundSearch,
  XCircle,
  type LucideIcon,
} from 'lucide-react'
import type { ComponentType } from 'react'
import type { CaseSummary } from '@/api/types'
import { LoopIcon } from '@/components/layout/logo'

export type Tone = 'danger' | 'warning' | 'success' | 'neutral' | 'accent'

/** What a reviewer needs to know about a case, in one word. Icon + text, never colour alone.
 *  "Needs attention" on the dashboard = attention + human + failed. */
export const NEEDS_ATTENTION: CaseState[] = ['attention', 'human', 'failed']
export type CaseState = 'reviewing' | 'attention' | 'human' | 'failed' | 'clear' | 'waiting'

type Icon = LucideIcon | ComponentType<{ className?: string }>

export const CASE_STATE: Record<CaseState, { label: string; tone: Tone; icon: Icon }> = {
  reviewing: { label: 'AI reviewing', tone: 'warning', icon: LoopIcon },
  attention: { label: 'Problems found', tone: 'danger', icon: AlertTriangle },
  human: { label: 'Needs a human', tone: 'warning', icon: UserRoundSearch },
  failed: { label: 'Review failed', tone: 'danger', icon: ShieldAlert },
  clear: { label: 'All clear', tone: 'success', icon: CheckCircle2 },
  waiting: { label: 'Not reviewed', tone: 'neutral', icon: CircleDashed },
}

export function caseState(c: Pick<CaseSummary, 'job_status' | 'status' | 'open_issues' | 'reviewed_version'>): CaseState {
  if (c.job_status === 'queued' || c.job_status === 'running') return 'reviewing'
  if (c.job_status === 'dead') return 'failed'
  if (c.open_issues > 0) return 'attention'
  // The AI could not decide something (e.g. unreadable document): a person must look.
  if (c.status === 'needs_human') return 'human'
  if (c.reviewed_version != null) return 'clear'
  return 'waiting'
}

/** One checklist result. */
export const CHECK_RESULT: Record<string, { label: string; tone: Tone; icon: LucideIcon }> = {
  clear: { label: 'Passed', tone: 'success', icon: CheckCircle2 },
  issue: { label: 'Problem', tone: 'danger', icon: XCircle },
  not_checked: { label: 'Not checked', tone: 'warning', icon: AlertTriangle },
  not_applicable: { label: 'Not applicable', tone: 'neutral', icon: CircleSlash },
}

export const DOC_TYPE: Record<string, string> = {
  photo_id: 'Photo ID',
  bank_statement: 'Bank statement',
  utility_bill: 'Utility bill',
  other: 'Other document',
}

export const FIELD_LABEL: Record<string, string> = {
  full_name: 'Full name',
  date_of_birth: 'Date of birth',
  address: 'Address',
  id_number: 'ID number',
}

/** Reviewer-friendly names for checklist items (timeline, "what changed"). */
export const CHECK_LABEL: Record<string, string> = {
  name_match: 'Full name',
  dob_match: 'Date of birth',
  address_match: 'Address',
  id_number_match: 'ID number',
  doc_photo_id: 'Photo ID document',
  doc_proof_of_address: 'Proof of address document',
  field_full_name: 'Full name on the form',
  field_date_of_birth: 'Date of birth on the form',
  field_address: 'Address on the form',
  field_id_number: 'ID number on the form',
}

export const checkLabel = (item: unknown) =>
  typeof item === 'string' ? (CHECK_LABEL[item] ?? item.replace(/_/g, ' ')) : ''
