import { guessDocType } from './drop-zone'

describe('guessDocType', () => {
  it('guesses from the file name', () => {
    expect(guessDocType('v1_photo_id.pdf')).toBe('photo_id')
    expect(guessDocType('Drivers-License.pdf')).toBe('photo_id')
    expect(guessDocType('october_bank_statement.pdf')).toBe('bank_statement')
    expect(guessDocType('water-bill.pdf')).toBe('utility_bill')
    expect(guessDocType('letter.pdf')).toBe('other')
  })
})
