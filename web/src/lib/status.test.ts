import { caseState } from './status'

const base = { job_status: 'published', status: 'open', open_issues: 0, reviewed_version: 1 } as const

describe('caseState', () => {
  it('says AI reviewing while a review is queued or running, whatever else is true', () => {
    expect(caseState({ ...base, job_status: 'queued', open_issues: 2 })).toBe('reviewing')
    expect(caseState({ ...base, job_status: 'running' })).toBe('reviewing')
  })
  it('separates problems found from "a person must look"', () => {
    expect(caseState({ ...base, open_issues: 1 })).toBe('attention')
    expect(caseState({ ...base, status: 'needs_human' })).toBe('human')
  })
  it('reports failed reviews, clear cases and unreviewed ones', () => {
    expect(caseState({ ...base, job_status: 'dead' })).toBe('failed')
    expect(caseState(base)).toBe('clear')
    expect(caseState({ ...base, job_status: null, reviewed_version: null })).toBe('waiting')
  })
})
