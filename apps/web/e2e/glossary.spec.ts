// SPEC D8 + K2: staff keep the glossary on a phone and on a PC.
import { expect, test } from '@playwright/test'
import { STAFF_EMAIL, expectNoSideScroll, expectTouchTargets, logIn, openMenu, uniqueWord } from './helpers'

test('staff add, edit and delete a glossary term', async ({ page }) => {
  const term = uniqueWord().slice(0, 8).toUpperCase()
  await logIn(page, STAFF_EMAIL)
  await openMenu(page, 'Glossary')
  await expect(page.getByRole('heading', { name: 'Glossary' })).toBeVisible()

  const form = page.getByRole('region', { name: 'Add a term' })
  await form.getByLabel('Term').fill(term)
  await form.getByLabel('Meaning').fill('a made-up meaning')
  await form.getByRole('button', { name: 'Add' }).click()
  const row = page.getByRole('listitem').filter({ hasText: term })
  await expect(row).toContainText('a made-up meaning')
  await expect(form.getByLabel('Term')).toHaveValue('')
  await expectTouchTargets(page)
  await expectNoSideScroll(page)

  await row.getByRole('button', { name: `Edit ${term}` }).click()
  // while editing, the term is inside an input: find the row by its Save button
  const editing = page.getByRole('listitem').filter({ has: page.getByRole('button', { name: 'Save' }) })
  await editing.getByLabel('Meaning').fill('a better meaning')
  await editing.getByRole('button', { name: 'Save' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: term })).toContainText('a better meaning')

  // the same term again (any case) is refused
  await form.getByLabel('Term').fill(term.toLowerCase())
  await form.getByLabel('Meaning').fill('x')
  await form.getByRole('button', { name: 'Add' }).click()
  await expect(page.getByText('This term is already in the glossary.')).toBeVisible()

  await page.getByRole('button', { name: `Delete ${term}` }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: term })).toHaveCount(0)
})
