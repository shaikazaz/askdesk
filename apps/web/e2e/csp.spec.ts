// SPEC I2: the web app runs with the CSP ENFORCED (CSP_MODE=enforce in the e2e stack) and
// no page causes a single violation: every main page, logged out, as a student and as an
// admin (login with 2FA, chat with an answer, documents).
import { type Page, expect, test } from '@playwright/test'
import { ADMIN_EMAIL, logIn, openMenu, signUpStudent, PASSWORD } from './helpers'

type Watch = { problems: string[] }

// Every securitypolicyviolation event (from any page in this tab, across navigations), CSP
// console errors and uncaught page errors.
async function watchCsp(page: Page): Promise<Watch> {
  const watch: Watch = { problems: [] }
  await page.exposeFunction('__reportCsp', (text: string) => watch.problems.push(text))
  await page.addInitScript(() => {
    document.addEventListener('securitypolicyviolation', (e) => {
      ;(window as unknown as { __reportCsp: (t: string) => void }).__reportCsp(
        `violation: ${e.effectiveDirective} ${e.blockedURI} on ${location.pathname}`,
      )
    })
  })
  page.on('console', (m) => {
    if (m.type() === 'error' && /content security policy|refused to/i.test(m.text())) {
      watch.problems.push(`console: ${m.text()}`)
    }
  })
  page.on('pageerror', (e) => watch.problems.push(`pageerror: ${e.message}`))
  return watch
}

async function visit(page: Page, path: string, heading: RegExp | string) {
  await page.goto(path)
  await expect(page.getByRole('heading', { name: heading }).first()).toBeVisible()
}

test('the CSP is sent and enforced on the pages', async ({ request }) => {
  const response = await request.get('/w/e2e/login')
  const headers = response.headers()
  expect(headers['content-security-policy']).toContain("script-src 'self'")
  expect(headers['content-security-policy']).toContain("frame-ancestors 'none'")
  expect(headers['content-security-policy']).not.toContain('unsafe-inline')
  expect(headers['x-content-type-options']).toBe('nosniff')
  expect(headers['referrer-policy']).toBe('strict-origin-when-cross-origin')
  // The API keeps its own stricter policy.
  const api = await request.get('/api/health')
  expect(api.headers()['content-security-policy']).toBe("default-src 'none'; frame-ancestors 'none'")
})

test('an injected inline script is blocked and reported (the watcher works)', async ({ page }) => {
  const watch = await watchCsp(page)
  await visit(page, '/w/e2e/login', 'Log in')
  await page.evaluate(() => {
    const s = document.createElement('script')
    s.textContent = 'window.__inlineRan = true'
    document.body.append(s)
  })
  await expect.poll(() => watch.problems.length).toBeGreaterThan(0)
  expect(await page.evaluate(() => (window as unknown as { __inlineRan?: boolean }).__inlineRan)).toBeUndefined()
  expect(watch.problems.join('\n')).toMatch(/script-src/)
})

test('public pages: no CSP violations', async ({ page }) => {
  const watch = await watchCsp(page)
  await visit(page, '/', 'AskDesk')
  await visit(page, '/w/e2e/login', 'Log in')
  await visit(page, '/w/e2e/signup', /Create/)
  await visit(page, '/verify-email#token=not-a-real-token', /Choose your password/)
  await visit(page, '/w/e2e/forgot-password', /password/i)
  await visit(page, '/privacy', /Privacy/)
  await visit(page, '/no-such-page', /not found/i)
  // The demo: one click, a guest asks (fake AI answer with citations).
  await page.goto('/')
  await page.getByRole('button', { name: /Try the demo/ }).click()
  await expect(page).toHaveURL(/\/chat$/)
  expect(watch.problems).toEqual([])
})

test('student: chat with an answer, security pages: no CSP violations', async ({ page }) => {
  const watch = await watchCsp(page)
  const email = await signUpStudent(page)
  await page.goto('/w/e2e/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.getByLabel('Your question').fill('What time should I reach the examination hall?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByRole('article', { name: 'Answer' })
  await expect(answer.getByText('Sources')).toBeVisible()
  await answer.locator('[data-inline-chip]').first().click()
  await expect(page.getByRole('dialog', { name: 'Source 1' })).toBeVisible()
  await page.keyboard.press('Escape')
  await visit(page, '/my-escalations', /escalations|questions/i)
  await visit(page, '/devices', 'Devices')
  await visit(page, '/security', 'Security')
  expect(watch.problems).toEqual([])
})

test('admin (2FA login): every staff and admin page, no CSP violations', async ({ page }) => {
  const watch = await watchCsp(page)
  await logIn(page, ADMIN_EMAIL)
  await openMenu(page, 'Documents')
  await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible()
  // A document's detail page (the seeded demo-style documents).
  await page.getByRole('link', { name: /Examination Rules/ }).first().click()
  await expect(page).toHaveURL(/\/documents\/[0-9a-f-]+$/)
  await expect(page.getByRole('heading').first()).toBeVisible()
  for (const [path, heading] of [
    ['/overview', /Overview/],
    ['/library', /Library/],
    ['/past-chats', /Past chats/],
    ['/admin/activity', /Activity log/],
    ['/escalations', /Escalation/],
    ['/approvals', /Approvals/],
    ['/verified-answers', /Verified answers/],
    ['/knowledge-gaps', /Knowledge gaps/],
    ['/glossary', /Glossary/],
    ['/insights', /Insights/],
    ['/answer-check', /Check an answer/],
    ['/admin/users', /Users/],
    ['/devices', 'Devices'],
    ['/security', 'Security'],
  ] as const) {
    await visit(page, path, heading)
  }
  expect(watch.problems).toEqual([])
})
