// SPEC I4: the privacy notice (phone + PC) and the chat's personal-information warning.
import { expect, test } from '@playwright/test'
import { expectNoSideScroll, expectTouchTargets } from './helpers'

test('the privacy page opens from the login page and fits the screen', async ({ page }) => {
  await page.goto('/w/e2e/login')
  await page.getByRole('link', { name: /Privacy/ }).click()
  await expect(page).toHaveURL(/\/privacy$/)
  await expect(page.getByRole('heading', { level: 1, name: /Privacy/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'How long we keep it' })).toBeVisible()
  await expect(page.getByRole('table')).toContainText('180 days')
  await expectNoSideScroll(page)
  await expectTouchTargets(page)
})

test('the chat warns before a question with a phone number, and can still send it', async ({ page }) => {
  await page.goto('/demo')
  await page.getByRole('button', { name: 'Start the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await expect(page.getByText(/Don.t type personal details/)).toBeVisible()
  await page.getByLabel('Your question').fill('Call me on 9876543210 about the exam hall')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const warning = page.getByRole('alert').filter({ hasText: 'phone number' })
  await expect(warning).toBeVisible()
  await expect(page.getByRole('article', { name: 'Answer' })).toHaveCount(0) // not sent
  await expectTouchTargets(page)
  await warning.getByRole('button', { name: 'Send anyway' }).click()
  await expect(page.getByRole('article', { name: 'Answer' })).toBeVisible()
})
