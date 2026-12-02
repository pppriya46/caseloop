import { initials, maskId, timeAgo } from './format'

describe('format', () => {
  it('masks ID numbers, keeping only the last four digits', () => {
    expect(maskId('123456789')).toBe('•••-••-6789')
    expect(maskId('123-456-789')).toBe('•••-••-6789')
    expect(maskId('12')).toBe('••••')
  })
  it('writes relative times', () => {
    const now = Date.parse('2026-12-01T12:00:00Z')
    expect(timeAgo('2026-12-01T11:59:50Z', now)).toBe('just now')
    expect(timeAgo('2026-12-01T11:55:00Z', now)).toBe('5 minutes ago')
    expect(timeAgo('2026-11-30T12:00:00Z', now)).toBe('yesterday')
  })
  it('makes initials', () => {
    expect(initials('Maya Rose Ortiz')).toBe('MR')
    expect(initials('  ')).toBe('')
  })
})
