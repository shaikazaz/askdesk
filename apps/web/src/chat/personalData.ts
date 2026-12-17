// SPEC I4 / B7: does a question look like it contains personal information? The phone and
// email patterns mirror apps/api/app/ingest/pii.py; the roll-number pattern is the
// workspace's own (from /me). Used only for a gentle warning: the user may still send.

export type PersonalKind = 'phone number' | 'email address' | 'roll number'

const PHONE = /(?<![\w+])(?:\+91[ -]?)?[6-9]\d{4}[ -]?\d{5}(?!\w)/
const EMAIL = /(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}/
const MAX_PATTERN = 200

export function rollPattern(source: string | null | undefined): RegExp | null {
  if (!source || source.length > MAX_PATTERN) return null
  try {
    return new RegExp(source)
  } catch {
    return null // a pattern JavaScript can't read: no roll-number warning
  }
}

export function personalDataKinds(text: string, roll: RegExp | null = null): PersonalKind[] {
  const found: PersonalKind[] = []
  if (PHONE.test(text)) found.push('phone number')
  if (EMAIL.test(text)) found.push('email address')
  if (roll) {
    const match = text.match(roll)
    if (match && match[0]) found.push('roll number')
  }
  return found
}
