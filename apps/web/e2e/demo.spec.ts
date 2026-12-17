// "Try the demo": one click → guest chat in the public demo workspace.
import { expect, test } from '@playwright/test'
import { expectNoSideScroll, expectTouchTargets } from './helpers'

test('the demo button opens a guest chat that answers with sources', async ({ page }) => {
  await page.goto('/')
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.getByRole('button', { name: 'Try the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await expect(page.getByText(/Demo session: public sample documents only/)).toBeVisible()

  await page.getByRole('button', { name: 'What time should I reach the exam hall?' }).click()
  const answer = page.getByRole('article', { name: 'Answer' })
  await expect(answer.getByText('This is a fake answer')).toBeVisible()
  await answer.getByRole('button', { name: /^Source 1 from / }).click()
  await expect(page.getByRole('dialog', { name: 'Source 1' }).locator('blockquote')).toBeVisible()
})

test('guests do not see staff pages', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Try the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.goto('/documents')
  await expect(page).toHaveURL(/\/chat$/)
})
