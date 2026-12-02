import { validateStep } from './new-case-page'

const ok = { full_name: 'Maya Rose Ortiz', date_of_birth: '1990-03-07', id_number: '123-456-789', street: '1420 Pearl Street', city: 'Boulder', state: 'CO', zip: '80302' }
const today = new Date('2026-12-02T12:00:00')

describe('validateStep', () => {
  it('accepts a complete application', () => {
    expect(validateStep(0, ok, [], today)).toEqual({})
    expect(validateStep(1, { ...ok, zip: '80302-1234' }, [], today)).toEqual({})
  })
  it('requires every field', () => {
    const empty = { full_name: '', date_of_birth: '', id_number: '', street: '', city: '', state: '', zip: '' }
    expect(Object.keys(validateStep(0, empty, [], today))).toEqual(['full_name', 'date_of_birth', 'id_number'])
    expect(Object.keys(validateStep(1, empty, [], today))).toEqual(['street', 'city', 'state', 'zip'])
  })
  it('checks formats and age', () => {
    const e0 = validateStep(0, { ...ok, full_name: 'Maya', date_of_birth: '2015-01-01', id_number: '12' }, [], today)
    expect(e0.full_name).toMatch(/first and a last/)
    expect(e0.date_of_birth).toMatch(/at least 18/)
    expect(e0.id_number).toMatch(/4–20/)
    expect(validateStep(0, { ...ok, date_of_birth: '2027-01-01' }, [], today).date_of_birth).toMatch(/future/)
    const e1 = validateStep(1, { ...ok, state: 'Colorado', zip: '8030' }, [], today)
    expect(e1.state).toMatch(/2-letter/)
    expect(e1.zip).toMatch(/5 digits/)
  })
  it('needs a photo ID and a proof of address', () => {
    const f = (docType: string) => ({ file: new File(['x'], 'a.pdf'), docType })
    expect(validateStep(2, ok, [], today).files).toMatch(/photo ID and a proof/)
    expect(validateStep(2, ok, [f('bank_statement')], today).files).toBe('Add a photo ID.')
    expect(validateStep(2, ok, [f('photo_id'), f('other')], today).files).toMatch(/proof of address/)
    expect(validateStep(2, ok, [f('photo_id'), f('utility_bill')], today)).toEqual({})
  })
})
