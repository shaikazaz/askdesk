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

  // 9E E4: a Try-these button is a seeded verified answer: instant, no AI call
  await page.getByRole('button', { name: 'When should I reach the exam hall?' }).click()
  const verified = page.getByRole('article', { name: 'Answer' }).first()
  await expect(verified.getByText(/45 minutes before the exam starts/)).toBeVisible()
  await expect(verified.getByText('Verified answer', { exact: true })).toBeVisible()

  // a typed question goes through search and the (fake) AI, with numbered sources
  await page.getByLabel('Your question').fill('What time should I reach the examination hall?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByRole('article', { name: 'Answer' }).last()
  await expect(answer.getByText('This is a fake answer')).toBeVisible()
  await answer.getByRole('button', { name: /^Source 1 from / }).click()
  await expect(page.getByRole('dialog', { name: 'Source 1' }).locator('blockquote')).toBeVisible()
})

test('every Try-these button answers at once from a verified answer', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Try the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  const questions = [
    'When should I reach the exam hall?',
    'When do Even Semester classes start?',
    'Is Ugadi 2027 on 8 April?',
    'When are the ECE lab exams?',
    'attendance kitna chahiye exam likhne ke liye?',
    '40 classes held, how many can I miss?',
    'What time does the college bus leave Gate 1?',
    'How much is the supplementary exam fee?',
  ]
  for (const q of questions) await expect(page.getByRole('button', { name: q })).toBeVisible()
  await page.getByRole('button', { name: 'Is Ugadi 2027 on 8 April?' }).click()
  const answer = page.getByRole('article', { name: 'Answer' })
  await expect(answer.getByText(/Ugadi is on 7 April 2027 \(Wednesday\)/)).toBeVisible()
  await expect(answer.getByText('Verified answer', { exact: true })).toBeVisible()
})

test('the staff tour opens from the start page without an account', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('link', { name: /a tour of the staff screens/ }).click()
  await expect(page).toHaveURL(/\/demo\/staff-tour$/)
  await expect(page.getByRole('heading', { level: 1, name: 'What coordinators see' })).toBeVisible()
  const first = page.getByRole('img').first()
  await expect(first).toBeVisible()
  expect(await first.evaluate((img: HTMLImageElement) => img.naturalWidth)).toBeGreaterThan(0)
  await expectNoSideScroll(page)
})

test('guests do not see staff pages', async ({ page }) => {
  await page.goto('/')
  await page.getByRole('button', { name: 'Try the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.goto('/documents')
  await expect(page).toHaveURL(/\/chat$/)
})
