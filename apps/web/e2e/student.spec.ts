// Sign-up → verify email (Mailpit) → log in → ask → open a citation.
import { expect, test } from '@playwright/test'
import { PASSWORD, expectNoSideScroll, expectTouchTargets, uniqueWord, verifyLinkFor } from './helpers'

test('a student signs up, confirms the email, logs in, asks and opens a citation', async ({ page }, info) => {
  const email = `student-${uniqueWord()}@e2e.test`

  await page.goto('/')
  await page.getByLabel('Workspace code').fill('e2e')
  await page.getByRole('button', { name: 'Continue to log in' }).click()
  await page.getByRole('link', { name: 'New here? Create an account' }).click()
  await page.getByLabel('College email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()

  // The link in the email: /verify-email#token=...
  const link = new URL(await verifyLinkFor(email))
  expect(link.pathname).toBe('/verify-email')
  await page.goto(link.pathname + link.hash)
  await expect(page.getByText('Your email is confirmed. You can log in now.')).toBeVisible()
  expect(new URL(page.url()).hash).toBe('') // the token left the address bar
  await page.getByRole('link', { name: 'Log in' }).click()

  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await expectTouchTargets(page)
  await expectNoSideScroll(page)

  await page.getByLabel('Your question').fill('What time should I reach the examination hall before the exam?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByRole('article', { name: 'Answer' })
  await expect(answer.getByText('This is a fake answer')).toBeVisible()
  await expect(answer.getByText('Sources')).toBeVisible()

  // The inline chip, then the full-size row in the Sources list.
  await answer.locator('[data-inline-chip]').first().click()
  const viewer = page.getByRole('dialog', { name: 'Source S1' })
  await expect(viewer.locator('blockquote')).toBeVisible()
  // Version-aware: the revised rules (45 minutes) are cited, never the replaced v1 (30).
  await expect(viewer).toContainText('Examination Rules 2026 (Revised)')
  await expect(viewer).toContainText('45 minutes')
  await expect(viewer).not.toContainText('30 minutes')
  await page.screenshot({ path: info.outputPath('source-viewer.png') })
  await viewer.getByRole('button', { name: 'Close' }).click()
  await expect(viewer).toBeHidden()
})

test('a wrong password shows a clear message', async ({ page }) => {
  await page.goto('/w/e2e/login')
  await page.getByLabel('Email').fill(`nobody-${uniqueWord()}@e2e.test`)
  await page.getByLabel('Password').fill('not-the-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Email or password is incorrect.')
})
