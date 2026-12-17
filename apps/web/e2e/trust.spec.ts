// The trust loop (SPEC F1-F4), on a phone and a PC, in Chromium and WebKit.
// 1. A student asks a coordinator → staff answer → the student sees the reply and gets the
//    email (Mailpit). (Escalating a not-found answer is tested in the API and web unit
//    tests: with the fake embedder, a "not found" answer depends on hash collisions.)
// 2. Staff A proposes a verified answer → A can't approve it → staff B approves → a student
//    gets "Verified answer to: '…'" → the source is replaced → needs review → not served.
import { expect, test } from '@playwright/test'
import {
  STAFF_B_EMAIL,
  STAFF_EMAIL,
  STUDENT_EMAIL,
  emailText,
  expectNoSideScroll,
  expectTouchTargets,
  logIn,
  openMenu,
  switchUser,
  uniqueWord,
} from './helpers'
import { makePdf } from './pdf'

test('a student escalates, staff answer, the student sees the reply and gets an email', async ({ page }) => {
  const word = uniqueWord()
  const question = `Can I join the ${word} quidditch team this term?`
  const reply = `There is no quidditch team; ask the sports office (${word}).`

  await test.step('student: ask a coordinator', async () => {
    await logIn(page, STUDENT_EMAIL)
    await page.getByRole('button', { name: 'Ask a coordinator' }).click()
    const dialog = page.getByRole('dialog', { name: 'Ask a coordinator' })
    await dialog.getByLabel('Your question').fill(question)
    await expectTouchTargets(page)
    await dialog.getByLabel(/Anything else/).fill('I want to join this term.')
    await dialog.getByRole('button', { name: 'Send to a coordinator' }).click()
    await expect(page.getByRole('dialog', { name: 'A coordinator has your question' })).toBeVisible()
  })

  await test.step('staff: queue → take → answer', async () => {
    await switchUser(page, STAFF_EMAIL)
    await openMenu(page, 'Escalations')
    await expect(page.getByRole('heading', { name: 'Escalations' })).toBeVisible()
    await expectTouchTargets(page)
    await expectNoSideScroll(page)
    await page.getByRole('link', { name: new RegExp(word) }).click()
    await expect(page.getByText('I want to join this term.')).toBeVisible()
    await expect(page.getByText('None (asked directly, not from an answer).')).toBeVisible()
    await page.getByRole('button', { name: 'Take it (mark in progress)' }).click()
    await expect(page.getByText(/taken by staff@e2e.test/)).toBeVisible()
    await page.getByLabel('Your answer to the student').fill(reply)
    await page.getByRole('button', { name: 'Send answer' }).click()
    await expect(page.getByText(/response time/)).toBeVisible()
    await expect(page.getByText('The student was emailed.')).toBeVisible()
    await expectTouchTargets(page)
    await expectNoSideScroll(page)
  })

  await test.step('student: sees the reply and the email', async () => {
    await switchUser(page, STUDENT_EMAIL)
    await openMenu(page, 'My questions to coordinators') // 9D ST11
    const card = page.getByRole('article', { name: question })
    await expect(card).toContainText(reply)
    await expect(card).toContainText('Answered')
    await expectNoSideScroll(page)
    const mail = await emailText(STUDENT_EMAIL, word)
    expect(mail).toContain(question)
    expect(mail).toContain(reply)
  })
})

test('four-eyes approval, a verified answer for students, and needs review after a replace', async ({ page }) => {
  test.setTimeout(240_000) // two uploads processed by the worker
  const word = uniqueWord()
  const title = `Canteen rules ${word}`
  const question = `When does the ${word} canteen open?`
  const verified = `The ${word} canteen opens at eight in the morning.`

  await test.step('staff A: upload and publish a source document', async () => {
    await logIn(page, STAFF_EMAIL)
    await openMenu(page, 'Documents')
    await page.getByRole('button', { name: 'Upload' }).click()
    const dialog = page.getByRole('dialog', { name: 'Upload a document' })
    await dialog.getByLabel(/File \(PDF/).setInputFiles({
      name: `canteen-${word}.pdf`,
      mimeType: 'application/pdf',
      buffer: makePdf([
        `Canteen rules ${word} for all students of the college.`,
        `The ${word} canteen opens at eight in the morning on working days.`,
        'Food may not be taken out of the canteen into the classrooms.',
      ]),
    })
    await dialog.getByLabel('Title').fill(title)
    await dialog.getByLabel('Document date').fill('2026-07-01')
    await dialog.getByRole('button', { name: 'Upload' }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
    // The Celery worker processes it; the page refreshes itself.
    await expect(page.getByText('Draft preview')).toBeVisible({ timeout: 60_000 })
    await page.getByRole('button', { name: 'Publish', exact: true }).click()
    await page.getByRole('dialog', { name: 'Publish this document?' }).getByRole('button', { name: 'Publish' }).click()
    await expect(page.getByRole('button', { name: 'Unpublish' })).toBeVisible()
  })

  await test.step('staff A: propose; A cannot approve it', async () => {
    await openMenu(page, 'Approvals')
    await page.getByRole('button', { name: 'Propose an answer' }).click()
    const dialog = page.getByRole('dialog', { name: 'Propose a verified answer' })
    await dialog.getByRole('textbox', { name: 'Question', exact: true }).fill(question)
    await dialog.getByRole('textbox', { name: 'Answer', exact: true }).fill(verified)
    await dialog.getByLabel('Filter documents').fill(word)
    await dialog.getByRole('checkbox', { name: new RegExp(title) }).check()
    await expectTouchTargets(page)
    await dialog.getByRole('button', { name: 'Propose' }).click()
    const card = page.getByRole('article', { name: question })
    await expect(card).toContainText('Proposed by staff@e2e.test')
    await expect(card).toContainText('a different staff member must approve it')
    await expect(card.getByRole('button', { name: 'Approve' })).toHaveCount(0)
    await expectNoSideScroll(page)
  })

  await test.step('staff B approves', async () => {
    await switchUser(page, STAFF_B_EMAIL)
    await openMenu(page, 'Approvals')
    const card = page.getByRole('article', { name: question })
    await expect(card).toContainText('Proposed by staff@e2e.test')
    await card.getByRole('button', { name: 'Approve' }).click()
    await expect(card).toBeHidden() // no longer waiting
    await page.getByRole('link', { name: 'Verified answers' }).click()
    await expect(page.getByRole('article', { name: question })).toContainText('approved by staff2@e2e.test')
  })

  await test.step('a student gets the verified answer', async () => {
    await switchUser(page, STUDENT_EMAIL)
    await page.getByLabel('Your question').fill(question)
    await page.getByRole('button', { name: 'Ask', exact: true }).click()
    const answer = page.getByRole('article', { name: 'Answer' })
    await expect(answer.getByText('Verified answer', { exact: true })).toBeVisible()
    await expect(answer.getByText(/Verified answer to:/)).toContainText(question)
    await expect(answer).toContainText(verified)
    await expect(answer).toContainText(title)
    await expectTouchTargets(page)
  })

  await test.step('staff A publishes a new version: the answer needs review', async () => {
    await switchUser(page, STAFF_EMAIL)
    await openMenu(page, 'Documents')
    await page.getByRole('link', { name: new RegExp(title) }).first().click()
    await page.getByRole('button', { name: 'Upload new version' }).click()
    const dialog = page.getByRole('dialog', { name: /New version of/ })
    await dialog.getByLabel(/File \(PDF/).setInputFiles({
      name: `canteen-${word}-v2.pdf`,
      mimeType: 'application/pdf',
      buffer: makePdf([
        `Canteen rules ${word} for all students of the college, revised.`,
        `The ${word} canteen opens at nine in the morning on working days.`,
        'Food may not be taken out of the canteen into the classrooms.',
      ]),
    })
    await dialog.getByLabel('Document date').fill('2026-08-01')
    await dialog.getByRole('button', { name: 'Upload' }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
    // The Celery worker processes it; the page refreshes itself.
    await expect(page.getByText('Draft preview')).toBeVisible({ timeout: 60_000 })
    await page.getByRole('button', { name: 'Publish', exact: true }).click()
    await page.getByRole('dialog', { name: 'Publish this document?' }).getByRole('button', { name: 'Publish' }).click()
    await expect(page.getByRole('button', { name: 'Unpublish' })).toBeVisible()

    await openMenu(page, 'Approvals')
    const card = page.getByRole('article', { name: question })
    await expect(card).toContainText('Needs review')
    await expect(card).toContainText('replaced by version 2')
  })

  await test.step('the student no longer gets the old verified answer', async () => {
    await switchUser(page, STUDENT_EMAIL)
    await page.getByLabel('Your question').fill(question)
    await page.getByRole('button', { name: 'Ask', exact: true }).click()
    const answer = page.getByRole('article', { name: 'Answer' })
    await expect(answer.getByText('This is a fake answer')).toBeVisible() // normal search
    await expect(answer.getByText(/Verified answer to:/)).toHaveCount(0)
    await expect(answer).not.toContainText(verified)
  })
})
