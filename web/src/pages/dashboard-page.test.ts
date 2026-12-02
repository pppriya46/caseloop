import type { CaseSummary } from '@/api/types'
import { nextNeedingAttention } from './dashboard-page'

const make = (id: string, over: Partial<CaseSummary>): CaseSummary => ({
  id, applicant: id, status: 'open', current_version: 1, reviewed_version: 1, open_issues: 0,
  created_at: '2026-12-01T10:00:00Z', job_status: 'published', updated_at: '2026-12-01T10:00:00Z', ...over,
})

describe('nextNeedingAttention', () => {
  it('picks the case that has waited longest among those needing a person', () => {
    const cases = [
      make('clear-old', { updated_at: '2026-11-01T00:00:00Z' }),
      make('issue-new', { open_issues: 1, updated_at: '2026-12-01T09:00:00Z' }),
      make('human-old', { status: 'needs_human', updated_at: '2026-11-20T00:00:00Z' }),
      make('reviewing', { open_issues: 3, job_status: 'running', updated_at: '2026-10-01T00:00:00Z' }),
    ]
    expect(nextNeedingAttention(cases)?.id).toBe('human-old')
    expect(nextNeedingAttention(cases, 'human-old')?.id).toBe('issue-new')
    expect(nextNeedingAttention([cases[0]!])).toBeUndefined()
  })
})

import { joinAddress } from './new-case-page'

describe('joinAddress', () => {
  it('builds the one-line address the checklist compares', () => {
    expect(joinAddress({ street: ' 1420 Pearl Street ', city: 'Boulder', state: 'co', zip: '80302' })).toBe('1420 Pearl Street, Boulder, CO 80302')
    expect(joinAddress({ street: '', city: '', state: '', zip: '' })).toBe('')
  })
})
