import { type Page, expect } from '@playwright/test'

export const PASSWORD = process.env.E2E_PASSWORD ?? 'e2e-only-password-123'
export const STAFF_EMAIL = 'staff@e2e.test'
const MAILPIT = process.env.MAILPIT_URL ?? 'http://localhost:8025'

// Letters only: a unique word can never look like a phone number (personal-data check).
export function uniqueWord(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(10))
  return Array.from(bytes, (b) => String.fromCharCode(97 + (b % 26))).join('')
}

export async function logIn(page: Page, email: string, password = PASSWORD) {
  await page.goto('/w/e2e/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(password)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
}

// The verification link from the newest email to `address` (Mailpit's API).
export async function verifyLinkFor(address: string): Promise<string> {
  let link: string | null = null
  await expect
    .poll(
      async () => {
        const search = await fetch(`${MAILPIT}/api/v1/search?query=${encodeURIComponent(`to:"${address}"`)}`)
        const found = (await search.json()) as { messages?: { ID: string }[] }
        const id = found.messages?.[0]?.ID
        if (!id) return null
        const message = (await (await fetch(`${MAILPIT}/api/v1/message/${id}`)).json()) as { Text: string }
        link = message.Text.match(/https?:\/\/\S+\/verify-email#token=[\w-]+/)?.[0] ?? null
        return link
      },
      { timeout: 30_000, message: `no verification email for ${address}` },
    )
    .not.toBeNull()
  return link!
}

// Every visible control must be at least 44 x 44 px (SPEC K2). Inline citation chips are
// small on purpose (a 44 px invisible tap area; the Sources list has full-size buttons).
export async function expectTouchTargets(page: Page) {
  const small = await page.evaluate(() => {
    const controls = document.querySelectorAll<HTMLElement>(
      'button, a[href], select, input:not([type=hidden]), textarea, summary, [role=button]',
    )
    const out: string[] = []
    for (const el of controls) {
      if (el.closest('[data-inline-chip]') || el.closest('.sr-only')) continue
      const box = el.getBoundingClientRect()
      const style = getComputedStyle(el)
      if (!box.width || !box.height || style.visibility === 'hidden') continue
      if (el instanceof HTMLInputElement && el.type === 'checkbox') {
        const label = el.closest('label')?.getBoundingClientRect()
        if (label && label.height >= 44) continue
      }
      if (box.height < 44 || box.width < 44) {
        out.push(`${el.tagName} "${(el.textContent || el.getAttribute('aria-label') || '').trim().slice(0, 30)}" ${Math.round(box.width)}x${Math.round(box.height)}`)
      }
    }
    return out
  })
  expect(small, 'controls smaller than 44 px').toEqual([])
}

export async function expectNoSideScroll(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow, 'page is wider than the screen').toBeLessThanOrEqual(0)
}
