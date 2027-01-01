// SPEC I4 / B7: the chat's personal-data check mirrors the server's patterns.
import { describe, expect, it } from 'vitest'
import { maskPersonalData, personalDataKinds, rollPattern } from './personalData'

describe('personal data in a question', () => {
  it.each([
    ['call me on 9876543210', ['phone number']],
    ['my number is +91 98765 43210', ['phone number']],
    ['mail ravi.kumar@student.example.edu please', ['email address']],
  ])('finds it in "%s"', (text, kinds) => {
    expect(personalDataKinds(text)).toEqual(kinds)
  })

  it.each([
    'When is the DBMS exam?',
    'Holidays in 2026-27 for semester 5',
    'Mon 6 13 20 27 3 10 17', // calendar rows are not phone numbers (as on the server)
    'Room 1234567890', // starts with 1: not an Indian mobile number
    'fee is 50000 rupees',
    'what is office@ hours',
  ])('leaves a normal question alone: "%s"', (text) => {
    expect(personalDataKinds(text)).toEqual([])
  })

  it("uses the workspace's roll-number pattern", () => {
    const roll = rollPattern('AP\\d{11}')
    expect(personalDataKinds('my roll is AP22110010123', roll)).toEqual(['roll number'])
    expect(personalDataKinds('AP exam dates', roll)).toEqual([])
  })

  it('ignores a missing, broken or too long pattern', () => {
    expect(rollPattern(null)).toBeNull()
    expect(rollPattern('')).toBeNull()
    expect(rollPattern('AP(\\d')).toBeNull()
    expect(rollPattern('x'.repeat(201))).toBeNull()
  })
})

describe('maskPersonalData (9C P2)', () => {
  it('masks phone, email and roll number like the server', () => {
    const roll = rollPattern('AP\\d{7}')
    expect(maskPersonalData('AP2211003 call 9876543210 or ravi@gmail.com', roll)).toBe(
      'AP*****03 call 98******10 or r***@gmail.com',
    )
  })
  it('leaves ordinary questions alone', () => {
    expect(maskPersonalData('When is the 2027 exam?')).toBe('When is the 2027 exam?')
  })
})
