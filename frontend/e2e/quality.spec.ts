// SPEC G1-G3 + 8B 7.7: feedback on an answer, citation chips with the document date.
import { expect, test } from '@playwright/test'
import { STAFF_EMAIL, STUDENT_EMAIL, expectNoSideScroll, expectTouchTargets, logIn, openMenu } from './helpers'

test('a student rates answers; a thumbs-down asks why', async ({ page }) => {
  await logIn(page, STUDENT_EMAIL)
  await page.getByLabel('Your question').fill('What time should I reach the examination hall before the exam?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByRole('article', { name: 'Answer' }).last()
  await expect(answer.getByText('This is a fake answer')).toBeVisible()

  // 7.7: the chip carries the document date
  await expect(answer.locator('[data-inline-chip]').first()).toContainText(/\d{4}/)

  await answer.getByRole('button', { name: 'Helpful', exact: true }).click()
  await expect(answer.getByText('Thanks for your feedback.')).toBeVisible()
  await expect(answer.getByRole('button', { name: 'Helpful', exact: true })).toHaveAttribute('aria-pressed', 'true')

  // change the vote: thumbs-down needs a reason
  await answer.getByRole('button', { name: 'Not helpful' }).click()
  const dialog = page.getByRole('dialog', { name: 'What was wrong with this answer?' })
  await expect(dialog.getByRole('button', { name: 'Send' })).toBeDisabled()
  await dialog.getByText('Outdated').click()
  await dialog.getByLabel('Tell us more (optional)').fill('The date changed last week')
  await expectTouchTargets(page)
  await dialog.getByRole('button', { name: 'Send' }).click()
  await expect(dialog).toBeHidden()
  await expect(answer.getByRole('button', { name: 'Not helpful' })).toHaveAttribute('aria-pressed', 'true')
  await expectNoSideScroll(page)
})

// D80: every step behind one answer, for staff only.
test('staff check an answer step by step', async ({ page }, info) => {
  await logIn(page, STAFF_EMAIL)
  await openMenu(page, 'Documents')
  await page.getByRole('link', { name: 'Check how it was made' }).click()
  await expect(page.getByRole('heading', { name: 'Check an answer' })).toBeVisible()
  await page.getByLabel('Question').fill('What time should I reach the examination hall before the exam?')
  await page.getByRole('button', { name: 'Check', exact: true }).click()
  await expect(page.getByRole('region', { name: 'Answer the student gets' })).toBeVisible()
  await expect(page.getByText('Given to the AI as S1', { exact: true })).toBeVisible()
  await page.getByText('Full prompt').click()
  await expect(page.getByText(/You are AskDesk/)).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('answer-check.png'), fullPage: true })
})
