// SPEC I1: XSS payloads saved through the real API (a question, a document title) are shown back as text: no dialog opens,
// no image or script from them loads, no element from them exists in the page.
import { type Page, expect, test } from '@playwright/test'
import { ADMIN_EMAIL, PASSWORD, logIn, signUpStudent, switchUser, uniqueWord } from './helpers'
import { makePdf } from './pdf'

const EVIL =
  '<img src=x onerror="alert(1)"> <script>alert(2)</script> [js](javascript:alert(3)) ![t](https://evil.example/t.png)'

type Watch = { problems: string[] }

function watchXss(page: Page): Watch {
  const watch: Watch = { problems: [] }
  page.on('dialog', async (d) => {
    watch.problems.push(`dialog: ${d.message()}`)
    await d.dismiss()
  })
  page.on('request', (r) => {
    const url = new URL(r.url())
    if (url.hostname === 'evil.example' || url.pathname === '/x') watch.problems.push(`request: ${r.url()}`)
  })
  return watch
}

async function expectInert(page: Page, watch: Watch) {
  expect(await page.locator('img[src="x"], script:not([src]), a[href^="javascript"]').count()).toBe(0)
  expect(watch.problems).toEqual([])
}

test('XSS payloads from students and staff are shown as plain text', async ({ page }) => {
  const watch = watchXss(page)

  // A student asks with a payload.
  const email = await signUpStudent(page)
  await page.goto('/w/e2e/login')
  await page.getByLabel('College email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.getByLabel('Your question').fill(`exam hall ${EVIL}`.slice(0, 490))
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('article', { name: 'Answer' })).toBeVisible()
  await expect(page.getByText(/<img src=x onerror/).first()).toBeVisible() // the question bubble
  await expectInert(page, watch)

  // Staff side: a document title.
  await switchUser(page, ADMIN_EMAIL)
  const pdf = makePdf([`XSS title test ${uniqueWord()}`, 'A short document used by the XSS browser test.'])
  const token = (await page.context().cookies()).find((c) => c.name === 'csrf_token')?.value ?? ''
  const upload = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': token },
    multipart: { file: { name: 'xss.pdf', mimeType: 'application/pdf', buffer: pdf }, title: `Doc ${EVIL}` },
  })
  expect(upload.status()).toBe(201)
  const doc = await upload.json()

  await page.goto('/documents')
  await expect(page.getByText(/Doc <img src=x/).first()).toBeVisible()
  await expectInert(page, watch)
  await page.goto(`/documents/${doc.id}/manage`)
  await expect(page.getByRole('heading', { name: /Doc <img src=x/ })).toBeVisible()
  await expectInert(page, watch)
})
