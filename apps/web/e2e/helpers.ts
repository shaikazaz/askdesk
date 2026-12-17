import { type Page, expect } from '@playwright/test'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import * as OTPAuth from 'otpauth'

export const PASSWORD = process.env.E2E_PASSWORD ?? 'playwright-only-pass-7341'
export const STAFF_EMAIL = 'staff@e2e.test'
export const STAFF_B_EMAIL = 'staff2@e2e.test' // a second staff member (SPEC F2)
export const ADMIN_EMAIL = 'admin@e2e.test'
export const STUDENT_EMAIL = 'student@e2e.test'
const MAILPIT = process.env.MAILPIT_URL ?? 'http://localhost:8025'

// SPEC A10: the seeded staff and admin have 2FA with this throwaway test secret (see
// docker-compose.yml); the student has none. Codes are computed like an authenticator app.
export const TOTP_SECRET = process.env.E2E_TOTP_SECRET ?? 'E2ETESTONLYTOTPSECRETAAAAAAAAAAA'
const TWO_FACTOR = new Map([STAFF_EMAIL, STAFF_B_EMAIL, ADMIN_EMAIL].map((e) => [e, TOTP_SECRET]))
const STEP_MS = 30_000

// A code can't be used twice (the server remembers the last 30-second step per user). Tests
// run one at a time, so remember the last step used per account and take the next one: the
// server accepts one step ahead; further ahead means waiting for the clock.
// The steps are also kept in a file: after a failed test Playwright starts a new worker
// process, and a forgotten step would be reused and refused (found in CI, Prompt 9B).
const STEPS_FILE = join(tmpdir(), 'askdesk-e2e-totp-steps.json')
const lastStep = {
  read(): Record<string, number> {
    try {
      return existsSync(STEPS_FILE) ? (JSON.parse(readFileSync(STEPS_FILE, 'utf-8')) as Record<string, number>) : {}
    } catch {
      return {}
    }
  },
  get(email: string): number | undefined {
    return this.read()[email]
  },
  set(email: string, step: number) {
    writeFileSync(STEPS_FILE, JSON.stringify({ ...this.read(), [email]: step }))
  },
}

export function rememberTwoFactor(email: string, secret: string) {
  TWO_FACTOR.set(email, secret)
}

export async function nextCode(email: string, secret = TWO_FACTOR.get(email)!): Promise<string> {
  for (;;) {
    const now = Math.floor(Date.now() / STEP_MS)
    const step = Math.max(now, (lastStep.get(email) ?? -1) + 1)
    if (step <= now + 1) {
      lastStep.set(email, step)
      const totp = new OTPAuth.TOTP({ secret: OTPAuth.Secret.fromBase32(secret), digits: 6, period: 30, algorithm: 'SHA1' })
      return totp.generate({ timestamp: step * STEP_MS })
    }
    await new Promise((r) => setTimeout(r, (now + 1) * STEP_MS - Date.now() + 200))
  }
}

// The login's code step: type the next code; if it is refused (e.g. the step was used by a
// run before a retry), try once more with a later step.
export async function enterTwoFactorCode(page: Page, email: string, done: RegExp = /\/chat$/) {
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.getByLabel('Authentication code').fill(await nextCode(email))
    // Decide by the server's answer, not by an alert on the page: an alert from an earlier
    // attempt may still be visible while this one succeeds (found in CI, Prompt 9B).
    const [response] = await Promise.all([
      page.waitForResponse((r) => r.url().endsWith('/api/auth/2fa/verify') && r.request().method() === 'POST'),
      page.getByRole('button', { name: 'Verify' }).click(),
    ])
    if (response.ok()) {
      await page.waitForURL(done)
      return
    }
    if (response.status() === 429) {
      // 9C2 QA5: too many attempts is not a reused code; wait as told and try a fresh step
      const wait = Number(response.headers()['retry-after'] ?? '5')
      await page.waitForTimeout(Math.min(wait, 60) * 1000)
    }
    lastStep.set(email, Math.floor(Date.now() / STEP_MS) + 1)
  }
  throw new Error(`2FA code refused twice for ${email}`)
}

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
  if (TWO_FACTOR.has(email)) {
    await expect(page.getByRole('heading', { name: 'Enter your code' })).toBeVisible()
    await enterTwoFactorCode(page, email)
  }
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
      if (el instanceof HTMLInputElement && (el.type === 'checkbox' || el.type === 'radio')) {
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

// The phone's Menu button, after the page has drawn its menu: a phone shows the button, a PC
// the menu itself. (Asking "is the button visible?" before the page rendered said no on a
// phone, so the menu stayed shut: flaky in CI, 9F.)
async function shellMenuButton(page: Page) {
  const menuButton = page.getByRole('button', { name: 'Menu' })
  const menu = page.getByRole('navigation', { name: 'Main' })
  await expect.poll(async () => (await menuButton.isVisible()) || (await menu.isVisible()), { timeout: 15_000 }).toBe(true)
  return menuButton
}

// Open a main-menu item on a phone (behind the Menu button) or a PC (sidebar).
export async function openMenu(page: Page, name: string) {
  const menuButton = await shellMenuButton(page)
  if (await menuButton.isVisible()) await menuButton.click()
  // 9C C9: "My escalations" may carry an unread badge ("1 new answer") in its name
  const escaped = name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  const exactOrBadge = new RegExp(`^${escaped}(?:\\s*\\d+ new answers?)?$`)
  await page.getByRole('navigation', { name: 'Main' }).getByRole('link', { name: exactOrBadge }).first().click()
}

// Log in as someone else in the same browser (cookies cleared: a fresh session).
export async function switchUser(page: Page, email: string) {
  await page.context().clearCookies()
  await logIn(page, email)
}

// The text of the newest email to `address` that contains `word` (Mailpit's API).
export async function emailText(address: string, word: string): Promise<string> {
  let text = ''
  await expect
    .poll(
      async () => {
        const query = encodeURIComponent(`to:"${address}" ${word}`)
        const found = (await (await fetch(`${MAILPIT}/api/v1/search?query=${query}`)).json()) as { messages?: { ID: string }[] }
        const id = found.messages?.[0]?.ID
        if (!id) return ''
        text = ((await (await fetch(`${MAILPIT}/api/v1/message/${id}`)).json()) as { Text: string }).Text
        return text
      },
      { timeout: 30_000, message: `no email to ${address} containing ${word}` },
    )
    .toContain(word)
  return text
}

// A new student account, not logged in yet. 9C Q6: sign-up asks only the email; the
// password is chosen on the page the Mailpit link opens.
export async function signUpStudent(page: Page): Promise<string> {
  const email = `student-${uniqueWord()}@e2e.test`
  await page.goto('/w/e2e/signup')
  await page.getByLabel('College email').fill(email)
  await page.getByRole('button', { name: 'Send the link' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()
  const link = new URL(await verifyLinkFor(email))
  await page.goto(link.pathname + link.hash)
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD)
  await page.getByLabel('Password again').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByText('Your email is confirmed and your password is set. You can log in now.')).toBeVisible()
  return email
}

export async function logOut(page: Page) {
  const menuButton = await shellMenuButton(page)
  if (await menuButton.isVisible()) await menuButton.click()
  await page.getByRole('button', { name: 'Log out' }).first().click()
  await expect(page).toHaveURL(/\/$/)
}
