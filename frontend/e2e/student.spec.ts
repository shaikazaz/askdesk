// Sign-up → verify email (Mailpit) → log in → ask → open a citation.
import { expect, test } from '@playwright/test'
import { PASSWORD, STUDENT_EMAIL, expectNoSideScroll, expectTouchTargets, logIn, openMenu, uniqueWord, verifyLinkFor } from './helpers'

test('a student signs up, confirms the email, logs in, asks and opens a citation', async ({ page }, info) => {
  const email = `student-${uniqueWord()}@e2e.test`

  await page.goto('/w/e2e/login')
  await page.getByRole('link', { name: 'Create account' }).click()
  await expect(page.getByText('Use your @e2e.test email.', { exact: false })).toBeVisible() // ST12
  await page.getByLabel('College email').fill(email)
  await page.getByRole('button', { name: 'Send the link' }).click()
  await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible()
  await expect(page.getByText(/Check Spam; the link is valid for 24 hours/)).toBeVisible()

  // The link in the email: /verify-email#token=... (9C Q6: the password is chosen there)
  const link = new URL(await verifyLinkFor(email))
  expect(link.pathname).toBe('/verify-email')
  await page.goto(link.pathname + link.hash)
  await expect(page.getByRole('heading', { name: 'Choose your password' })).toBeVisible()
  await expect.poll(() => new URL(page.url()).hash).toBe('') // the token left the address bar
  await page.getByLabel('Password', { exact: true }).fill(PASSWORD)
  await page.getByLabel('Password again').fill(PASSWORD)
  await page.getByRole('button', { name: 'Create account' }).click()
  await expect(page.getByText('Your email is confirmed and your password is set. You can log in now.')).toBeVisible()
  await page.getByRole('link', { name: 'Log in' }).click()

  await page.getByLabel('College email').fill(email)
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
  const viewer = page.getByRole('dialog', { name: 'Source 1' })
  await expect(viewer.locator('blockquote')).toBeVisible()
  // Version-aware: the revised rules (45 minutes) are cited, never the replaced v1 (30).
  await expect(viewer).toContainText('Examination Rules 2026 (Revised)')
  // The AI reads whole documents (D81), so source 1 is the start of the page: open all of it.
  await viewer.getByRole('button', { name: 'Open page 1' }).click()
  await expect(viewer).toContainText('examination hall 45 minutes before')
  await expect(viewer).not.toContainText('examination hall 30 minutes before')
  await page.screenshot({ path: info.outputPath('source-viewer.png') })
  await viewer.getByRole('button', { name: 'Close' }).click()
  await expect(viewer).toBeHidden()
})

test('a wrong password shows a clear message', async ({ page }) => {
  await page.goto('/w/e2e/login')
  await page.getByLabel('College email').fill(`nobody-${uniqueWord()}@e2e.test`)
  await page.getByLabel('Password').fill('not-the-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Email or password is incorrect.')
})

test('Stop ends an answer; the question stays in Past chats and can be asked again', async ({ page }) => {
  await logIn(page, STUDENT_EMAIL)
  const question = `Which hall is it, ${uniqueWord()}?`
  await page.route('**/api/ask', () => undefined) // an answer that never comes
  await page.getByLabel('Your question').fill(question)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await page.getByRole('button', { name: 'Stop' }).click()
  await expect(page.getByText('You stopped this answer.')).toBeVisible()
  await expectTouchTargets(page)
  await page.unroute('**/api/ask')
  await page.getByRole('button', { name: 'Ask again' }).click()
  await expect(page.getByRole('button', { name: 'Copy answer' })).toBeVisible()
  await expect(page.getByText(question, { exact: true })).toHaveCount(1)
  await openMenu(page, 'Past chats')
  await expect(page.getByRole('button', { name: question }).first()).toBeVisible()
})
