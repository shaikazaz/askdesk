// SPEC I1: XSS payloads saved through the real API (a question, an escalation, a staff
// answer, a glossary meaning, a document title) are shown back as text: no dialog opens,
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

// Calls the API like the web app does (session cookies + the CSRF header).
async function api(page: Page, method: string, path: string, data?: unknown) {
  const token = (await page.context().cookies()).find((c) => c.name === 'csrf_token')?.value ?? ''
  const response = await page.request.fetch(`/api${path}`, { method, data, headers: { 'X-CSRF-Token': token } })
  expect(response.ok(), `${method} ${path}: ${await response.text()}`).toBe(true)
  return response.json()
}

test('XSS payloads from students and staff are shown as plain text', async ({ page }) => {
  const watch = watchXss(page)

  // A student asks with a payload and asks a coordinator with one.
  const email = await signUpStudent(page)
  await page.goto('/w/e2e/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.getByLabel('Your question').fill(`exam hall ${EVIL}`.slice(0, 490))
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await expect(page.getByRole('article', { name: 'Answer' })).toBeVisible()
  await expect(page.getByText(/<img src=x onerror/).first()).toBeVisible() // the question bubble
  await expectInert(page, watch)
  const escalation = await api(page, 'POST', '/escalations', { question: `Help ${EVIL}` })

  // Staff side: the queue item, a staff answer, a glossary meaning and a document title.
  await switchUser(page, ADMIN_EMAIL)
  await page.goto(`/escalations/${escalation.id}`)
  await expect(page.getByRole('heading', { name: /Help <img src=x/ })).toBeVisible()
  await api(page, 'POST', `/escalations/${escalation.id}/answer`, { answer: `Answer ${EVIL}` })
  await api(page, 'POST', '/glossary', { term: `X${uniqueWord().slice(0, 6)}`, expansion: EVIL })
  const pdf = makePdf([`XSS title test ${uniqueWord()}`, 'A short document used by the XSS browser test.'])
  const token = (await page.context().cookies()).find((c) => c.name === 'csrf_token')?.value ?? ''
  const upload = await page.request.post('/api/documents', {
    headers: { 'X-CSRF-Token': token },
    multipart: { file: { name: 'xss.pdf', mimeType: 'application/pdf', buffer: pdf }, title: `Doc ${EVIL}` },
  })
  expect(upload.status()).toBe(201)
  const doc = await upload.json()

  await page.goto(`/escalations/${escalation.id}`)
  await expect(page.getByText(/Answer <img src=x/)).toBeVisible()
  await expectInert(page, watch)
  await page.goto('/glossary')
  await expect(page.getByText(EVIL).first()).toBeVisible()
  await expectInert(page, watch)
  await page.goto('/documents')
  await expect(page.getByText(/Doc <img src=x/).first()).toBeVisible()
  await expectInert(page, watch)
  await page.goto(`/documents/${doc.id}`)
  await expect(page.getByRole('heading', { name: /Doc <img src=x/ })).toBeVisible()
  await expectInert(page, watch)

  // The student reads the staff answer.
  await page.context().clearCookies()
  await page.goto('/w/e2e/login')
  await page.getByLabel('Email').fill(email)
  await page.getByLabel('Password').fill(PASSWORD)
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await page.goto('/my-escalations')
  await expect(page.getByText(/Answer <img src=x/)).toBeVisible()
  await expectInert(page, watch)
})
