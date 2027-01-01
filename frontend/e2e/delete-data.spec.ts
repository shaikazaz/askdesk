// SPEC I4: a student deletes their data (typed confirmation + "Confirm it's you"), lands on
// the login page with a message, gets the confirmation email, and can't log in again.
import { expect, test } from '@playwright/test'
import { PASSWORD, emailText, expectNoSideScroll, expectTouchTargets, signUpStudent } from './helpers'

test('a student deletes their data and can no longer log in', async ({ page }) => {
  const email = await signUpStudent(page)
  await page.goto('/w/e2e/login')
  await page.getByLabel('College email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.getByLabel('Your question').fill('What time should I reach the examination hall?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('article', { name: 'Answer' })).toBeVisible()

  await page.goto('/account')
  const section = page.getByRole('region', { name: 'Delete my data' })
  await expect(section.getByRole('button', { name: 'Delete my data' })).toBeDisabled()
  await section.getByLabel('Type DELETE to confirm').fill('DELETE')
  await expectTouchTargets(page)
  await expectNoSideScroll(page)

  // The login counts as a fresh password for 5 minutes (D20). To show the re-auth dialog,
  // the first DELETE gets the server's own "reauth_required" reply (as in security.spec.ts).
  let intercepted = false
  await page.route('**/api/me', async (route) => {
    if (route.request().method() === 'DELETE' && !intercepted) {
      intercepted = true
      await route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({ error: { code: 'reauth_required', message: "Please confirm it's you.", request_id: 'e2e' } }),
      })
      return
    }
    await route.continue()
  })
  await section.getByRole('button', { name: 'Delete my data' }).click()
  const dialog = page.getByRole('dialog', { name: "Confirm it's you" })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Your password').fill(PASSWORD)
  await dialog.getByRole('button', { name: 'Confirm' }).click()

  await expect(page).toHaveURL(/\/w\/e2e\/login$/)
  await expect(page.getByText(/Your data was deleted/)).toBeVisible()
  expect(intercepted).toBe(true)
  expect(await emailText(email, 'deleted')).toContain('logged out everywhere')

  // The account is gone: the same email and password are refused.
  await page.getByLabel('College email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page.getByRole('alert')).toHaveText('Email or password is incorrect.')
})
