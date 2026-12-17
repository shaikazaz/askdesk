// 9F Part 2: human-like journeys through the real UI (the API only to set things up), at phone
// and desktop size in Chromium and WebKit. Each follows one person from start to end; a failure
// keeps a screenshot and a trace (playwright.config.ts). Checks that only need the server (other
// workspaces, CSRF, devices, 2FA lockout) run once, in the chromium-desktop project.
import { readFile } from 'node:fs/promises'
import { type APIRequestContext, type Page, expect, request as playwrightRequest, test } from '@playwright/test'
import * as OTPAuth from 'otpauth'
import {
  ADMIN_EMAIL,
  PASSWORD,
  STAFF_B_EMAIL,
  STAFF_EMAIL,
  STUDENT_EMAIL,
  emailText,
  expectNoSideScroll,
  expectTouchTargets,
  logIn,
  nextCode,
  openMenu,
  signUpStudent,
  switchUser,
  uniqueWord,
} from './helpers'
import { makePdf } from './pdf'

const BASE = process.env.E2E_BASE_URL ?? 'http://localhost:4173'
const TRY_THESE: [string, RegExp][] = [
  ['When should I reach the exam hall?', /45 minutes before the exam starts/],
  ['When do Even Semester classes start?', /11 January 2027/],
  ['Is Ugadi 2027 on 8 April?', /7 April 2027 \(Wednesday\)/],
  ['When are the ECE lab exams?', /21 December 2026/],
  ['attendance kitna chahiye exam likhne ke liye?', /at least 75% attendance/],
  ['40 classes held, how many can I miss?', /at most 10 classes/],
  ['What time does the college bus leave Gate 1?', /7:30 AM/],
  ['How much is the supplementary exam fee?', /Rs\. 750 per course/],
]

const serverChecks = () => test.info().project.name === 'chromium-desktop'

/** Uncaught page errors seen while the journey runs (must stay empty). */
function watchErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('pageerror', (e) => errors.push(e.message))
  return errors
}

/** Ask and wait for THIS question's answer to finish. (Waiting on "the last answer" right
 *  after the click saw the previous, finished answer: found in CI, 9F.) */
async function ask(page: Page, question: string) {
  const answers = page.getByRole('article', { name: 'Answer' })
  const before = await answers.count()
  await page.getByLabel('Your question').fill(question)
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(answers).toHaveCount(before + 1, { timeout: 30_000 })
  const answer = answers.nth(before)
  await expect(answer).toHaveAttribute('aria-busy', 'false', { timeout: 30_000 })
  return answer
}

/** Open the phone menu if there is one, once the page has drawn its header. (Checking the
 *  Menu button before the page rendered skipped it on WebKit: found in CI, 9F.) */
async function openPhoneMenu(page: Page) {
  await expect(page.getByLabel('Your question')).toBeVisible()
  const menu = page.getByRole('button', { name: 'Menu' })
  if (await menu.isVisible()) await menu.click()
}

/** Questions no document can answer. The fake embedder hashes each word into one of 1024
 *  slots, and the demo documents use 789 of them, so made-up words usually "match" something.
 *  These words hash into free slots (checked against the demo and test texts); a document an
 *  earlier test uploaded could still share a slot, so the journey tries the next pair. */
const NOT_FOUND = ['tiger koala?', 'tennis yoga?', 'dragon wizard?', 'kitten zombie?']

async function studentLogIn(page: Page, email: string) {
  await page.goto('/w/e2e/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
}

type ApiSession = { api: APIRequestContext; csrf: () => Promise<Record<string, string>> }

async function apiAs(email: string): Promise<ApiSession> {
  const api = await playwrightRequest.newContext({ baseURL: BASE })
  const login = await api.post('/api/w/e2e/auth/login', { data: { email, password: PASSWORD } })
  expect(login.status(), await login.text()).toBe(200)
  if ((await login.json()).two_factor_required) {
    const verify = await api.post('/api/auth/2fa/verify', { data: { code: await nextCode(email) } })
    expect(verify.status(), await verify.text()).toBe(200)
  }
  const csrf = async () => ({
    'X-CSRF-Token': (await api.storageState()).cookies.find((c) => c.name === 'csrf_token')?.value ?? '',
  })
  return { api, csrf }
}

/** Turn 2FA on for a just-signed-up student, as the Security page does (a fresh login). */
async function enableTwoFactor(email: string): Promise<void> {
  const { api, csrf } = await apiAs(email)
  const setup = await api.post('/api/me/2fa/setup', { headers: await csrf() })
  expect(setup.status(), await setup.text()).toBe(200)
  const secret = OTPAuth.Secret.fromBase32((await setup.json()).secret)
  const code = new OTPAuth.TOTP({ secret, digits: 6, period: 30, algorithm: 'SHA1' }).generate()
  const enable = await api.post('/api/me/2fa/enable', { headers: await csrf(), data: { code } })
  expect(enable.status(), await enable.text()).toBe(200)
  await api.dispose()
}

/** Answer the "Confirm it's you" dialog (the password, and a code for a 2FA account). */
async function confirmItsYou(page: Page, twoFactorEmail?: string) {
  const dialog = page.getByRole('dialog', { name: "Confirm it's you" })
  await expect(dialog).toBeVisible()
  await dialog.getByLabel('Your password').fill(PASSWORD)
  if (twoFactorEmail) await dialog.getByLabel('Authentication code').fill(await nextCode(twoFactorEmail))
  await dialog.getByRole('button', { name: 'Confirm' }).click()
}

/** The first `method` call to `pattern` gets the server's own "reauth_required" reply: the
 *  login a journey just made still counts as a fresh password (D20), so the dialog would not
 *  show otherwise (as in delete-data.spec.ts). */
async function askForReauthOnce(page: Page, pattern: string, method: string) {
  let done = false
  await page.route(pattern, async (route) => {
    if (route.request().method() === method && !done) {
      done = true
      await route.fulfill({
        status: 403,
        contentType: 'application/json',
        body: JSON.stringify({ error: { code: 'reauth_required', message: "Please confirm it's you.", request_id: 'e2e' } }),
      })
      return
    }
    await route.continue()
  })
}

test('1. a recruiter tries the demo: every Try-these button, a citation, the staff tour, privacy', async ({ page }) => {
  const errors = watchErrors(page)
  const started = Date.now()
  await page.goto('/')
  await expect(page.getByRole('heading', { level: 1, name: 'AskDesk' })).toBeVisible()
  await page.getByRole('button', { name: 'Try the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await expect(page.getByText(/Demo date: 17 Dec 2026/)).toBeVisible()
  for (const [question, expected] of TRY_THESE) {
    await page.getByRole('button', { name: question, exact: true }).click()
    const answer = page.getByRole('article', { name: 'Answer' }).last()
    await expect(answer.getByText('Verified answer', { exact: true })).toBeVisible()
    await expect(answer).toContainText(expected)
    await page.getByRole('button', { name: 'New chat' }).click()
  }
  const answer = await ask(page, 'What time should I reach the examination hall?')
  await answer.getByRole('button', { name: /^Source 1 from / }).first().click()
  await expect(page.getByRole('dialog', { name: 'Source 1' }).locator('blockquote')).toBeVisible()
  await page.keyboard.press('Escape')
  await page.goto('/demo/staff-tour')
  await expect(page.getByRole('heading', { level: 1, name: 'What coordinators see' })).toBeVisible()
  await expectNoSideScroll(page)
  await page.goto('/privacy')
  await expect(page.getByRole('heading', { level: 1, name: 'Privacy: how AskDesk uses your data' })).toBeVisible()
  await page.goto('/chat')
  await openPhoneMenu(page)
  await page.getByRole('button', { name: 'Leave the demo' }).first().click()
  await expect(page).toHaveURL(/\/$/)
  expect(errors).toEqual([])
  expect(Date.now() - started).toBeLessThan(90_000) // Try-these answer at once: no AI call
})

test('2. an ECE 2nd-year student, from sign-up to deleting their data', async ({ page, context, browserName }) => {
  test.setTimeout(240_000)
  const errors = watchErrors(page)
  const email = await signUpStudent(page)
  await studentLogIn(page, email)
  let lost = NOT_FOUND[0]

  await test.step('two taps: ECE, then 2nd year', async () => {
    const card = page.getByRole('region', { name: 'Which branch are you in?' })
    await card.getByRole('button', { name: 'ECE', exact: true }).click()
    await page.getByRole('button', { name: '2nd year' }).click()
    await expect(page.getByText('Your branch: ECE, 2nd year')).toBeVisible()
  })

  await test.step('a general, a branch, a Hinglish, a maths and a personal question', async () => {
    await expect(await ask(page, 'What time should I reach the examination hall?')).toContainText('This is a fake answer')
    // the ECE circular comes first for an ECE student, and the answer says who it is for
    await expect(await ask(page, 'When are the laboratory end examinations?')).toContainText('Source 1 is for ECE students.')
    await expect(await ask(page, 'kal college hai?')).not.toContainText('Something went wrong')
    await expect(await ask(page, '40 classes held, how many can I miss?')).toContainText(/at most 10 classes/)
    await expect(await ask(page, 'meri attendance?')).toContainText("can't see personal records")
  })

  await test.step('not found: thumbs-down, then ask a coordinator', async () => {
    let notFound = await ask(page, NOT_FOUND[0])
    for (const next of NOT_FOUND.slice(1)) {
      if (await notFound.getByText('Not found', { exact: true }).isVisible()) break
      lost = next
      notFound = await ask(page, next)
    }
    await expect(notFound.getByText('Not found', { exact: true })).toBeVisible()
    await notFound.getByRole('button', { name: 'Not helpful' }).click()
    const why = page.getByRole('dialog', { name: 'What was wrong with this answer?' })
    await why.getByText('Wrong', { exact: true }).click()
    await why.getByRole('button', { name: 'Send' }).click()
    await expect(notFound.getByText('Thanks for your feedback.')).toBeVisible()
    await notFound.getByRole('button', { name: 'Ask a coordinator' }).click()
    const escalate = page.getByRole('dialog', { name: 'Ask a coordinator' })
    await escalate.getByLabel(/Anything else the coordinator should know/).fill('I could not find it in the circulars.')
    await escalate.getByRole('button', { name: 'Send to a coordinator' }).click()
    await page.getByRole('dialog', { name: 'A coordinator has your question' }).getByRole('button', { name: 'Close' }).click()
  })

  await test.step('a reload mid-chat keeps the chat; copy an answer', async () => {
    await page.reload()
    await expect(page.getByText(lost).first()).toBeVisible()
    // The clipboard needs a secure page (HTTPS or localhost); CI opens http://web-e2e:4173,
    // so "Copied" is checked only where the browser allows it (unit test: chat9d.test.tsx).
    const clipboard = browserName === 'chromium' && (await page.evaluate(() => window.isSecureContext))
    if (clipboard) await context.grantPermissions(['clipboard-read', 'clipboard-write'])
    const first = page.getByRole('article', { name: 'Answer' }).first()
    await first.getByRole('button', { name: 'Copy answer' }).click()
    if (clipboard) await expect(first.getByRole('button', { name: 'Copied' })).toBeVisible()
  })

  await test.step('a coordinator answers: an unread badge, the reply and the email', async () => {
    const { api, csrf } = await apiAs(STAFF_EMAIL)
    const queue = (await (await api.get('/api/escalations?status=open')).json()) as { id: string; question: string }[]
    const mine = queue.find((e) => e.question === lost)
    expect(mine, 'the escalation is in the staff queue').toBeTruthy()
    expect((await api.post(`/api/escalations/${mine!.id}/take`, { headers: await csrf() })).status()).toBe(200)
    const reply = 'It is not in the circulars; the exam cell can tell you.'
    const sent = await api.post(`/api/escalations/${mine!.id}/answer`, { headers: await csrf(), data: { answer: reply } })
    expect(sent.status(), await sent.text()).toBe(200)
    await api.dispose()
    await page.reload()
    await openPhoneMenu(page)
    const link = page
      .getByRole('navigation', { name: 'Main' })
      .getByRole('link', { name: /^My questions to coordinators\s*1 new answer$/ })
    await expect(link).toBeVisible()
    await link.click()
    await expect(page.getByRole('article', { name: lost })).toContainText(reply)
    expect(await emailText(email, 'exam cell')).toContain('exam cell')
  })

  await test.step('Devices, then delete my data; the login is refused afterwards', async () => {
    await openMenu(page, 'Devices')
    await expect(page.getByRole('heading', { name: 'Devices' })).toBeVisible()
    await expect(page.getByText('This device', { exact: true })).toBeVisible()
    await expectNoSideScroll(page)
    await page.goto('/security')
    const section = page.getByRole('region', { name: 'Delete my data' })
    await section.getByLabel('Type DELETE to confirm').fill('DELETE')
    await askForReauthOnce(page, '**/api/me', 'DELETE')
    await section.getByRole('button', { name: 'Delete my data' }).click()
    await confirmItsYou(page)
    await expect(page.getByText('Your data was deleted. You were logged out everywhere.')).toBeVisible()
    await page.getByLabel('Email').fill(email)
    await page.getByLabel('Password').fill(PASSWORD)
    await page.getByRole('button', { name: 'Log in' }).click()
    await expect(page.getByRole('alert')).toHaveText('Email or password is incorrect.')
  })
  expect(errors).toEqual([])
})

test('3. a Civil student who skips the branch question is asked which branch', async ({ page }) => {
  const email = await signUpStudent(page)
  await studentLogIn(page, email)
  await page.getByRole('region', { name: 'Which branch are you in?' }).getByRole('button', { name: 'Skip' }).click()
  await expect(page.getByText('No branch set')).toBeVisible()
  const answer = await ask(page, 'When are the laboratory end examinations?')
  await expect(answer).toContainText('Which branch are you in? The documents give different rules for')
  await expect(answer).toContainText(/ECE and ME|ME and ECE/)
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
})

test('4 + 5. staff: upload, personal data, applies to, escalation, verified answer, second approver, new version, glossary, CSV', async ({
  page,
}) => {
  test.setTimeout(360_000) // two uploads processed by the worker
  const word = uniqueWord()
  const title = `Hostel notice ${word}`
  const question = `When does the ${word} hostel gate close?`

  await test.step('setup: a student asks a coordinator (API)', async () => {
    const { api, csrf } = await apiAs(STUDENT_EMAIL)
    const made = await api.post('/api/escalations', {
      headers: await csrf(),
      data: { question: `Is the ${word} hostel open in the holidays?` },
    })
    expect(made.status(), await made.text()).toBe(201)
    await api.dispose()
  })

  await test.step('staff A (2FA): upload a notice with a phone number, for ECE only', async () => {
    await logIn(page, STAFF_EMAIL)
    await openMenu(page, 'Documents')
    await page.getByRole('button', { name: 'Upload' }).click()
    const dialog = page.getByRole('dialog', { name: 'Upload a document' })
    await dialog.getByLabel(/File \(PDF/).setInputFiles({
      name: `hostel-${word}.pdf`,
      mimeType: 'application/pdf',
      buffer: makePdf([
        `Hostel notice ${word} for ECE students.`,
        `The ${word} hostel gate closes at ten in the night.`,
        'Warden phone 9876543210.',
      ]),
    })
    await dialog.getByLabel('Title').fill(title)
    await dialog.getByLabel('Document date').fill('2026-12-01')
    await dialog.getByRole('group', { name: 'Branches' }).getByRole('checkbox', { name: 'ECE' }).check()
    await dialog.getByRole('button', { name: 'Upload' }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByRole('heading', { name: title, exact: true })).toBeVisible()
    await expect(page.getByText('Draft preview')).toBeVisible({ timeout: 90_000 })
  })

  await test.step('the personal-data warning: confirm, then publish', async () => {
    await expect(page.getByText('Phone numbers: 1')).toBeVisible()
    await page.getByRole('button', { name: 'I checked it: OK to publish' }).click()
    await page.getByRole('button', { name: 'Publish', exact: true }).click()
    await page.getByRole('dialog', { name: 'Publish this document?' }).getByRole('button', { name: 'Publish' }).click()
    await expect(page.getByRole('button', { name: 'Unpublish' })).toBeVisible()
    await expect(page.getByText(/ECE students/).first()).toBeVisible()
  })

  await test.step('staff A answers the escalation', async () => {
    await openMenu(page, 'Escalations')
    await page.getByRole('link', { name: new RegExp(word) }).click()
    await page.getByRole('button', { name: 'Take it (mark in progress)' }).click()
    await page.getByLabel('Your answer to the student').fill(`Yes, the ${word} hostel stays open.`)
    await page.getByRole('button', { name: 'Send answer' }).click()
    await expect(page.getByText('The student was emailed.')).toBeVisible()
  })

  await test.step('staff A proposes a verified answer and cannot approve it', async () => {
    await openMenu(page, 'Approvals')
    await page.getByRole('button', { name: 'Propose an answer' }).click()
    const dialog = page.getByRole('dialog', { name: 'Propose a verified answer' })
    await dialog.getByRole('textbox', { name: 'Question', exact: true }).fill(question)
    await dialog.getByRole('textbox', { name: 'Answer', exact: true }).fill(`The ${word} hostel gate closes at ten in the night.`)
    await dialog.getByLabel('Filter documents').fill(word)
    await dialog.getByRole('checkbox', { name: new RegExp(title) }).check()
    await dialog.getByRole('button', { name: 'Propose' }).click()
    const card = page.getByRole('article', { name: question })
    await expect(card).toContainText('a different staff member must approve it')
    await expect(card.getByRole('button', { name: 'Approve' })).toHaveCount(0)
  })

  await test.step('staff B approves it', async () => {
    await switchUser(page, STAFF_B_EMAIL)
    await openMenu(page, 'Approvals')
    await page.getByRole('article', { name: question }).getByRole('button', { name: 'Approve' }).click()
    await expect(page.getByRole('article', { name: question })).toBeHidden()
  })

  await test.step('staff A: a new version replaces the old one; the answer needs review again', async () => {
    await switchUser(page, STAFF_EMAIL)
    await openMenu(page, 'Documents')
    await page.getByRole('link', { name: new RegExp(title) }).first().click()
    await page.getByRole('button', { name: 'Upload new version' }).click()
    const dialog = page.getByRole('dialog', { name: /^New version of/ })
    await dialog.getByLabel(/File \(PDF/).setInputFiles({
      name: `hostel-${word}-v2.pdf`,
      mimeType: 'application/pdf',
      buffer: makePdf([`Hostel notice ${word} (revised).`, `The ${word} hostel gate now closes at nine in the night.`, 'Students must show their ID card at the gate.']),
    })
    await dialog.getByLabel('Document date').fill('2026-12-10')
    await dialog.getByRole('button', { name: 'Upload' }).click()
    await expect(dialog).toBeHidden()
    await expect(page.getByText('Draft preview')).toBeVisible({ timeout: 90_000 })
    await page.getByRole('button', { name: 'Publish', exact: true }).click()
    await page.getByRole('dialog', { name: 'Publish this document?' }).getByRole('button', { name: 'Publish' }).click()
    await expect(page.getByRole('button', { name: 'Unpublish' })).toBeVisible()
    await openMenu(page, 'Approvals')
    await expect(page.getByRole('article', { name: question })).toBeVisible() // back in the queue
  })

  await test.step('glossary, insights and the review CSV (BOM, no model names, masked)', async () => {
    const term = uniqueWord().slice(0, 7).toUpperCase()
    await openMenu(page, 'Glossary')
    const form = page.getByRole('region', { name: 'Add a term' })
    await form.getByLabel('Term').fill(term)
    await form.getByLabel('Meaning').fill('a journey test term')
    await form.getByRole('button', { name: 'Add' }).click()
    await expect(page.getByRole('listitem').filter({ hasText: term })).toBeVisible()
    await openMenu(page, 'Insights')
    await expect(page.getByRole('region', { name: 'Numbers' })).toBeVisible()
    const download = page.waitForEvent('download')
    await page.getByRole('button', { name: 'Make a review CSV' }).click()
    const csv = await readFile((await (await download).path())!)
    expect([...csv.subarray(0, 3)]).toEqual([0xef, 0xbb, 0xbf]) // UTF-8 BOM: Excel shows Telugu/Hindi right
    const text = csv.toString('utf8')
    expect(text).toContain('id,question,answer,sources,grade,note')
    expect(text).not.toContain('fake-chat') // blind review: no model names
    expect(text).not.toMatch(/9876543210/) // phone numbers are masked
  })
  await expectNoSideScroll(page)
})

test('6. an admin changes a role with re-auth, resets 2FA, deletes a user, checks the audit log', async ({ page }) => {
  test.setTimeout(240_000)
  const email = await signUpStudent(page)
  await enableTwoFactor(email)
  await logIn(page, ADMIN_EMAIL)
  await openMenu(page, 'Users')

  await askForReauthOnce(page, '**/api/admin/users/*', 'PATCH')
  await page.getByLabel(`Role of ${email}`).selectOption('staff')
  await page.getByRole('dialog', { name: `Make ${email} staff?` }).getByRole('button', { name: 'Change role' }).click()
  await confirmItsYou(page, ADMIN_EMAIL)
  await expect(page.getByLabel(`Role of ${email}`)).toHaveValue('staff')

  await page.getByRole('button', { name: `Reset 2FA of ${email}` }).click()
  await page.getByRole('dialog', { name: `Reset 2FA of ${email}?` }).getByRole('button', { name: 'Reset 2FA' }).click()
  await expect(page.getByRole('button', { name: `Reset 2FA of ${email}` })).toHaveCount(0)

  await page.getByRole('button', { name: `Delete user data of ${email}` }).click()
  await page.getByRole('dialog', { name: `Delete the data of ${email}?` }).getByRole('button', { name: 'Delete user data' }).click()
  await expect(page.getByLabel(`Role of ${email}`)).toHaveCount(0)
  await expectNoSideScroll(page)

  // The audit log has no screen yet (API only, SPEC I3): all three actions are in it.
  const { api } = await apiAs(ADMIN_EMAIL)
  const log = (await (await api.get('/api/admin/audit-logs?limit=100')).json()) as { action: string }[]
  expect(log.map((r) => r.action)).toEqual(expect.arrayContaining(['role_change', '2fa_reset', 'data_deletion']))
  await api.dispose()
})

test('7. an attacker-ish visitor: other ids, no CSRF, a 4th device, XSS text, two tabs, offline, 2FA lockout', async ({
  page,
  context,
}) => {
  test.setTimeout(300_000)
  const evil = `<img src=x onerror="window.__xss=1"><script>window.__xss=1</script> ${uniqueWord()}`
  const email = await signUpStudent(page)

  if (serverChecks()) {
    await test.step("another workspace's document id: 404", async () => {
      const guest = await playwrightRequest.newContext({ baseURL: BASE })
      expect((await guest.post('/api/auth/guest')).status()).toBe(201)
      const csrf = (await guest.storageState()).cookies.find((c) => c.name === 'csrf_token')?.value ?? ''
      const asked = await guest.post('/api/ask', {
        data: { question: 'What time should I reach the examination hall?' },
        headers: { 'X-CSRF-Token': csrf },
      })
      const demoDocument = /"document_id":\s*"([0-9a-f-]{36})"/.exec(await asked.text())?.[1]
      expect(demoDocument, 'a demo answer cites a demo document').toBeTruthy()
      const staff = await apiAs(STAFF_EMAIL)
      expect((await staff.api.get(`/api/documents/${demoDocument}`)).status()).toBe(404)
      await Promise.all([guest.dispose(), staff.api.dispose()])
    })

    await test.step('no CSRF header: 403; with it: 204', async () => {
      const { api, csrf } = await apiAs(STUDENT_EMAIL)
      expect((await api.post('/api/auth/logout')).status()).toBe(403)
      expect((await api.post('/api/auth/logout', { headers: await csrf() })).status()).toBe(204)
      await api.dispose()
    })

    await test.step('a 4th device login logs out the oldest, with an email', async () => {
      const devices = [await apiAs(email), await apiAs(email), await apiAs(email)]
      expect((await devices[0].api.get('/api/me')).status()).toBe(200)
      const fourth = await apiAs(email)
      expect((await devices[0].api.get('/api/me')).status()).toBe(401)
      expect((await fourth.api.get('/api/me')).status()).toBe(200)
      expect(await emailText(email, 'oldest')).toContain('oldest')
      await Promise.all([...devices, fourth].map((d) => d.api.dispose()))
    })
  }

  await test.step('XSS strings in the question and the coordinator note stay text', async () => {
    await studentLogIn(page, email)
    await expect(page.getByLabel('Your question')).toBeVisible()
    const card = page.getByRole('region', { name: 'Which branch are you in?' })
    await expect(card).toBeVisible() // a new account is asked once
    await card.getByRole('button', { name: 'Skip' }).click()
    await ask(page, evil)
    await expect(page.getByText(evil).first()).toBeVisible()
    await page.getByRole('button', { name: 'Ask a coordinator' }).first().click()
    const escalate = page.getByRole('dialog', { name: 'Ask a coordinator' })
    await expect(escalate).toBeVisible()
    const own = escalate.getByLabel('Your question')
    if (await own.count()) await own.fill(evil) // opened from the header: type the question
    await escalate.getByLabel(/Anything else the coordinator should know/).fill(evil)
    await escalate.getByRole('button', { name: 'Send to a coordinator' }).click()
    await page.getByRole('dialog', { name: 'A coordinator has your question' }).getByRole('button', { name: 'Close' }).click()
    await openMenu(page, 'My questions to coordinators')
    await expect(page.getByText(evil).first()).toBeVisible()
    expect(await page.evaluate(() => (window as unknown as { __xss?: number }).__xss)).toBeUndefined()
  })

  await test.step('two tabs: both stay logged in (no logout storm)', async () => {
    const second = await context.newPage()
    await second.goto('/chat')
    await Promise.all([page.goto('/chat'), second.reload()])
    await expect(page.getByLabel('Your question')).toBeVisible()
    await expect(second.getByLabel('Your question')).toBeVisible()
    await second.close()
  })

  await test.step('offline and back: no redirect loop', async () => {
    await context.setOffline(true)
    await page.getByLabel('Your question').fill('What time should I reach the examination hall?')
    await page.getByRole('button', { name: 'Ask', exact: true }).click()
    await context.setOffline(false)
    await page.goto('/chat')
    await expect(page).toHaveURL(/\/chat$/)
    await expect(page.getByLabel('Your question')).toBeVisible()
    await expectTouchTargets(page)
  })

  if (serverChecks()) {
    await test.step('wrong 2FA codes until the lockout (last: it locks this account)', async () => {
      await enableTwoFactor(email)
      const thief = await playwrightRequest.newContext({ baseURL: BASE })
      const login = await thief.post('/api/w/e2e/auth/login', { data: { email, password: PASSWORD } })
      expect((await login.json()).two_factor_required).toBe(true)
      const statuses: number[] = []
      for (let i = 0; i < 12; i++) statuses.push((await thief.post('/api/auth/2fa/verify', { data: { code: '000000' } })).status())
      expect(statuses[0]).toBe(401)
      expect(statuses.at(-1)).toBe(429)
      await thief.dispose()
    })
  }
})
