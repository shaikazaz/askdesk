// Staff upload → processing → draft → publish, from a phone or a PC.
import { expect, test } from '@playwright/test'
import { STAFF_EMAIL, expectNoSideScroll, expectTouchTargets, logIn, uniqueWord } from './helpers'
import { makePdf } from './pdf'

test('staff upload a PDF and publish it', async ({ page }) => {
  const word = uniqueWord()
  const title = `Hostel rules ${word}`
  await logIn(page, STAFF_EMAIL)

  if (await page.getByRole('button', { name: 'Menu' }).isVisible()) {
    await page.getByRole('button', { name: 'Menu' }).click()
  }
  await page.getByRole('link', { name: 'Documents' }).first().click()
  await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)

  await page.getByRole('button', { name: 'Upload' }).click()
  const dialog = page.getByRole('dialog', { name: 'Upload a document' })
  await dialog.getByLabel(/File \(PDF/).setInputFiles({
    name: `hostel-${word}.pdf`,
    mimeType: 'application/pdf',
    buffer: makePdf([
      `Hostel rules ${word} for all students of the college.`,
      'The hostel gate closes at ten in the night on every working day.',
      'Visitors may meet students in the common room on Sundays only.',
    ]),
  })
  await dialog.getByLabel('Title').fill(title)
  await dialog.getByLabel('Document date').fill('2026-07-01')
  await dialog.getByRole('button', { name: 'Upload' }).click()

  await expect(page.getByRole('heading', { name: title })).toBeVisible()
  // The Celery worker processes it; the page refreshes itself.
  await expect(page.getByText('Draft', { exact: true }).first()).toBeVisible({ timeout: 60_000 })
  await expect(page.getByText('Draft preview')).toBeVisible()
  await expectTouchTargets(page)

  await page.getByRole('button', { name: 'Publish' }).click()
  const confirm = page.getByRole('dialog', { name: 'Publish this document?' })
  await confirm.getByRole('button', { name: 'Publish' }).click()
  await expect(page.getByText('Published', { exact: true }).first()).toBeVisible()
  await expect(page.getByRole('button', { name: 'Unpublish' })).toBeVisible()
})
