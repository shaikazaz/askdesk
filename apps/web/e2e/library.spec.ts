// D84: past chats, the library, the staff overview and the admin's activity log, in a real
// browser on a phone and a PC.
import { expect, test } from '@playwright/test'
import { ADMIN_EMAIL, STAFF_EMAIL, STUDENT_EMAIL, expectNoSideScroll, expectTouchTargets, logIn, openMenu } from './helpers'

test('a student finds a document, reads it, and opens and deletes a past chat', async ({ page }, info) => {
  await logIn(page, STUDENT_EMAIL)
  const question = `What time should I reach the hall, ${info.project.name}?`
  await page.getByLabel('Your question').fill(question)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByText('This is a fake answer').first()).toBeVisible()

  // from a citation to the whole document
  await page.locator('[data-inline-chip]').first().click()
  await page.getByRole('dialog').getByRole('link', { name: 'Read the whole document' }).click()
  await expect(page).toHaveURL(/\/library\/[0-9a-f-]{36}/)
  await expect(page.getByRole('article')).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('library-document.png'), fullPage: true })

  await openMenu(page, 'Library')
  await expect(page.getByRole('heading', { name: 'Library' })).toBeVisible()
  await page.getByLabel('Search by title').fill('zzz nothing')
  await expect(page.getByText(/No documents match/)).toBeVisible()
  await page.getByLabel('Search by title').fill('')
  await expect(page.locator('main a[href^="/library/"]').first()).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('library.png'), fullPage: true })

  await openMenu(page, 'Past chats')
  const chat = page.getByRole('button', { name: new RegExp(`^What time should I reach the hall, ${info.project.name}`) })
  await expect(chat.first()).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('past-chats.png'), fullPage: true })
  await chat.first().click()
  await expect(page.getByText('This is a fake answer').first()).toBeVisible()
  await openMenu(page, 'Past chats')
  await page.getByRole('button', { name: `Delete the chat "${question}"` }).first().click()
  await page.getByRole('dialog').getByRole('button', { name: 'Delete' }).click()
  await expect(page.getByRole('dialog')).toBeHidden()
})

test('the chat start page lists documents and past chats', async ({ page }, info) => {
  await logIn(page, STUDENT_EMAIL)
  await expect(page.getByRole('region', { name: "What's new" }).getByRole('link').first()).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('chat-start.png'), fullPage: true })
})

test('staff see the overview and the document filters', async ({ page }, info) => {
  await logIn(page, STAFF_EMAIL)
  await openMenu(page, 'Overview')
  await expect(page.getByRole('region', { name: 'Waiting for you' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Documents', exact: true }).getByText('Published', { exact: true })).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('overview.png'), fullPage: true })
  await openMenu(page, 'Documents')
  await page.getByLabel('Category').selectOption({ label: 'Examinations' })
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('documents.png'), fullPage: true })
})

test('an admin reads the activity log', async ({ page }, info) => {
  await logIn(page, ADMIN_EMAIL)
  await openMenu(page, 'Activity log')
  await expect(page.getByRole('heading', { name: 'Activity log' })).toBeVisible()
  await page.getByLabel('Show').selectOption({ label: 'Published a document' })
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.screenshot({ path: info.outputPath('activity.png'), fullPage: true })
})
