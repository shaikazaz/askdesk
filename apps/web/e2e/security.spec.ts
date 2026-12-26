// Login security (SPEC A10-A15) in a real browser, at phone and PC size, Chromium and WebKit.
// The 2FA codes are computed from the secret shown on the setup page (as an authenticator
// app would) with the otpauth library.
import { type Page, expect, test } from '@playwright/test'
import {
  ADMIN_EMAIL,
  PASSWORD,
  STAFF_EMAIL,
  STUDENT_EMAIL,
  emailText,
  enterTwoFactorCode,
  expectNoSideScroll,
  expectTouchTargets,
  logIn,
  logOut,
  nextCode,
  openMenu,
  rememberTwoFactor,
  signUpStudent,
  uniqueWord,
} from './helpers'
import { makePdf } from './pdf'

async function passwordStep(page: Page, email: string) {
  await page.goto('/w/e2e/login')
  await page.getByLabel('College email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
}

// Set up 2FA on the setup page: read the key shown for manual entry, type the first code,
// keep the backup codes. Returns them.
async function setUpTwoFactor(page: Page, email: string): Promise<string[]> {
  await page.getByRole('button', { name: 'Show the QR code' }).click()
  const qr = page.getByRole('img', { name: /QR code/ })
  await expect(qr).toBeVisible()
  expect(await qr.getAttribute('src')).toMatch(/^data:image\/svg\+xml/) // made by our server
  const secret = ((await page.getByTestId('totp-secret').textContent()) ?? '').replace(/\s/g, '')
  rememberTwoFactor(email, secret)
  await page.getByLabel('6-digit code').fill(await nextCode(email))
  await page.getByRole('button', { name: 'Turn on two-factor authentication' }).click()
  const list = page.getByRole('list', { name: 'Backup codes' })
  await expect(list.getByRole('listitem')).toHaveCount(10)
  const codes = await list.getByRole('listitem').allTextContents()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.getByRole('checkbox', { name: /written down my backup codes/ }).check()
  await page.getByRole('button', { name: 'Continue' }).click()
  return codes
}

test('a new staff member must set up 2FA (QR on screen), then logs in with a code', async ({ page, browser }) => {
  const email = await signUpStudent(page)

  // The admin (2FA on) makes the new account staff (API only: the Users page is gone, D101).
  const adminContext = await browser.newContext()
  const admin = await adminContext.newPage()
  await logIn(admin, ADMIN_EMAIL)
  const users = (await (await admin.request.get('/api/admin/users')).json()) as { id: string; email: string }[]
  const csrf = (await adminContext.cookies()).find((c) => c.name === 'csrf_token')?.value ?? ''
  const changed = await admin.request.patch(`/api/admin/users/${users.find((u) => u.email === email)!.id}`, {
    headers: { 'X-CSRF-Token': csrf },
    data: { role: 'staff' },
  })
  expect(changed.status(), await changed.text()).toBe(200)
  await adminContext.close()

  // First login as staff: straight to the setup page; staff pages are locked until done.
  await passwordStep(page, email)
  await expect(page).toHaveURL(/\/setup-2fa$/)
  await expect(page.getByText('Staff and admins must use two-factor authentication')).toBeVisible()
  await page.goto('/documents')
  await expect(page).toHaveURL(/\/setup-2fa$/)
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await setUpTwoFactor(page, email)
  await expect(page).toHaveURL(/\/documents$/)

  // Next login asks for the code.
  await logOut(page)
  await passwordStep(page, email)
  await expect(page.getByRole('heading', { name: 'Enter your code' })).toBeVisible()
  await expectTouchTargets(page)
  await enterTwoFactorCode(page, email)
})

test('a student turns 2FA on; a backup code works once', async ({ page }) => {
  const email = await signUpStudent(page)
  await passwordStep(page, email)
  await expect(page).toHaveURL(/\/chat$/) // optional for students: no code yet
  await openMenu(page, 'Account')
  await page.getByRole('link', { name: 'Set up two-factor authentication' }).click()
  const codes = await setUpTwoFactor(page, email)
  await expect(page).toHaveURL(/\/account$/)
  await expect(page.getByText('Backup codes left: 10 of 10.')).toBeVisible()

  for (const expectWorks of [true, false]) {
    await logOut(page)
    await passwordStep(page, email)
    await page.getByLabel('Authentication code').fill(codes[0])
    await page.getByRole('button', { name: 'Verify' }).click()
    if (expectWorks) {
      await expect(page).toHaveURL(/\/chat$/)
    } else {
      await expect(page.getByRole('alert')).toContainText('The code is not correct')
      await enterTwoFactorCode(page, email) // the app code still works
    }
  }
})

test('Devices: a second browser, the new-login email, log out all other devices', async ({ page, browser }) => {
  await logIn(page, STUDENT_EMAIL)
  const otherContext = await browser.newContext()
  const other = await otherContext.newPage()
  await logIn(other, STUDENT_EMAIL) // a new device id: a new-login email
  // The subject is "New sign-in to your AskDesk account"; the body names the device.
  const email = await emailText(STUDENT_EMAIL, 'has not used before')
  expect(email).toContain('Not you? Reset your password')
  expect(email).not.toMatch(/\b\d{1,3}(\.\d{1,3}){3}\b/) // no IP address
  expect(email).toMatch(/Device: \w+/)

  await openMenu(page, 'Account')
  const list = page.getByRole('list', { name: 'Signed-in devices' })
  await expect(list.getByText('This device')).toHaveCount(1)
  expect(await list.getByRole('listitem').count()).toBeGreaterThanOrEqual(2)
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await page.getByRole('button', { name: 'Log out all other devices' }).click()
  await page.getByRole('button', { name: 'Log out others' }).click()
  await expect(page.getByText(/other devices? (was|were) logged out/)).toBeVisible()
  await expect(list.getByRole('listitem')).toHaveCount(1)

  await other.goto('/account') // the other browser is logged out at once
  await expect(other).toHaveURL(/\/$/)
  await otherContext.close()
})

test('a common password is refused with the reason', async ({ page }) => {
  await logIn(page, STUDENT_EMAIL)
  await openMenu(page, 'Account')
  await page.getByLabel('Current password').fill(PASSWORD)
  await page.getByLabel('New password', { exact: true }).fill('password123')
  await page.getByLabel('New password again').fill('password123')
  await page.getByRole('button', { name: 'Change password' }).click()
  await expect(page.getByRole('alert')).toContainText('too common')
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
})

test('deleting a document asks to confirm it is you, then deletes it', async ({ page }) => {
  // Processing the upload + waiting for a fresh 30-second code window can take a minute.
  test.setTimeout(150_000)
  const word = uniqueWord()
  await logIn(page, STAFF_EMAIL)
  await openMenu(page, 'Documents')
  await page.getByRole('button', { name: 'Upload' }).click()
  const upload = page.getByRole('dialog', { name: 'Upload a document' })
  await upload.getByLabel(/File \(PDF/).setInputFiles({
    name: `old-notice-${word}.pdf`,
    mimeType: 'application/pdf',
    buffer: makePdf([`Old notice ${word} about the library timings for all students.`, 'The library opens at nine.']),
  })
  await upload.getByLabel('Title').fill(`Old notice ${word}`)
  await upload.getByLabel('Document date').fill('2026-07-01')
  await upload.getByRole('button', { name: 'Upload' }).click()
  await expect(page.getByRole('heading', { name: `Old notice ${word}` })).toBeVisible()
  await expect(page.getByText('Draft', { exact: true }).first()).toBeVisible({ timeout: 60_000 })

  // The login itself counts as a fresh password for 5 minutes. To see the dialog without
  // waiting, the first DELETE gets the server's "reauth_required" reply; the re-auth and
  // the retried DELETE go to the real API.
  let intercepted = false
  await page.route('**/api/documents/*', async (route) => {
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
  await page.getByRole('button', { name: 'Delete' }).click()
  await page.getByRole('dialog', { name: 'Delete this document?' }).getByRole('button', { name: 'Delete' }).click()
  const dialog = page.getByRole('dialog', { name: "Confirm it's you" })
  await expect(dialog).toBeVisible()
  await expectTouchTargets(page)
  await dialog.getByLabel('Your password').fill(PASSWORD)
  await dialog.getByLabel('Authentication code').fill(await nextCode(STAFF_EMAIL))
  await dialog.getByRole('button', { name: 'Confirm' }).click()
  await expect(page).toHaveURL(/\/documents$/)
  expect(intercepted).toBe(true)
  await expect(page.getByText(`Old notice ${word}`)).toHaveCount(0)
})
