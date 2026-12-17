// 9E E6: a light concurrency smoke on the e2e stack (FakeLLM): parallel asks and parallel
// publishing must give 0 server errors and no deadlock, and the daily question count must be
// exact (the class of race bugs 9C Q3 and 9C2 SE2 fixed). API level, so it runs in one
// Playwright project only.
import { type APIRequestContext, expect, request as playwrightRequest, test } from '@playwright/test'
import { PASSWORD, STAFF_EMAIL, STUDENT_EMAIL, nextCode, uniqueWord } from './helpers'
import { makePdf } from './pdf'

test.skip(({ browserName, isMobile }) => browserName !== 'chromium' || !!isMobile, 'API-level: one project is enough')

const BASE = process.env.E2E_BASE_URL ?? 'http://localhost:4173'

async function session(email: string): Promise<{ api: APIRequestContext; csrf: () => Promise<Record<string, string>> }> {
  const api = await playwrightRequest.newContext({ baseURL: BASE })
  const login = await api.post('/api/w/e2e/auth/login', { data: { email, password: PASSWORD } })
  expect(login.status(), await login.text()).toBe(200)
  if ((await login.json()).two_factor_required) {
    const verify = await api.post('/api/auth/2fa/verify', { data: { code: await nextCode(email) } })
    expect(verify.status(), await verify.text()).toBe(200)
  }
  const csrf = async () => {
    const cookie = (await api.storageState()).cookies.find((c) => c.name === 'csrf_token')
    return { 'X-CSRF-Token': cookie?.value ?? '' }
  }
  return { api, csrf }
}

function events(body: string): { event: string; data: Record<string, unknown> }[] {
  return body
    .trim()
    .split('\n\n')
    .map((block) => {
      const event = /^event: (.*)$/m.exec(block)?.[1] ?? ''
      const data = /^data: (.*)$/m.exec(block)?.[1] ?? '{}'
      return { event, data: JSON.parse(data) }
    })
}

async function ask(api: APIRequestContext, headers: Record<string, string>, question: string) {
  const r = await api.post('/api/ask', { data: { question }, headers, timeout: 60_000 })
  expect(r.status(), await r.text()).toBe(200)
  return events(await r.text())
}

test('20 questions at once: every one answered, and the daily count is exact', async () => {
  const { api, csrf } = await session(STUDENT_EMAIL)
  const headers = await csrf()
  const first = await ask(api, headers, 'What time should I reach the examination hall?')
  const before = first[0].data.remaining_today as number
  const all = await Promise.all(
    Array.from({ length: 20 }, (_, i) => ask(api, headers, `What time should I reach the examination hall? (${i})`)),
  )
  for (const stream of all) {
    const done = stream.find((e) => e.event === 'done')
    expect(done, JSON.stringify(stream.at(-1))).toBeTruthy()
    expect(['answer', 'not_found', 'clarify', 'verified']).toContain(done!.data.answer_type)
  }
  const last = await ask(api, headers, 'What time should I reach the examination hall?')
  expect(before - (last[0].data.remaining_today as number)).toBe(21) // 20 at once + this one
  await api.dispose()
})

// 12+ words: a page with fewer real words is skipped (CHUNK_MIN_WORDS), so the PDF would fail
test('5 publishes and 5 unpublishes at once: no server error, one winner for a double publish', async () => {
  test.setTimeout(180_000)
  const { api, csrf } = await session(STAFF_EMAIL)
  const word = uniqueWord()
  const ids: string[] = []
  for (let i = 0; i < 5; i++) {
    const r = await api.post('/api/documents', {
      headers: await csrf(),
      multipart: {
        file: { name: `smoke-${word}-${i}.pdf`, mimeType: 'application/pdf', buffer: makePdf([`Smoke ${word} rule ${i}.`, `The ${word} office opens at ${8 + i} AM.`, 'Visitors must sign the register at the front desk.']) },
        title: `Smoke ${word} ${i}`,
        doc_date: '2026-12-01',
      },
    })
    expect(r.status(), await r.text()).toBe(201)
    ids.push((await r.json()).id)
  }
  await expect
    .poll(async () => (await Promise.all(ids.map(async (id) => (await (await api.get(`/api/documents/${id}`)).json()).status))).join(','), {
      timeout: 120_000,
    })
    .toBe('draft,draft,draft,draft,draft')

  const headers = await csrf()
  const publish = await Promise.all([...ids, ids[0]].map((id) => api.post(`/api/documents/${id}/publish`, { headers })))
  const codes = publish.map((r) => r.status())
  expect(codes.filter((c) => c >= 500)).toEqual([])
  expect(codes.filter((c) => c === 200)).toHaveLength(5) // the double publish of ids[0] got a 409
  expect(codes.filter((c) => c === 409)).toHaveLength(1)

  const unpublish = await Promise.all(ids.map((id) => api.post(`/api/documents/${id}/unpublish`, { headers })))
  expect(unpublish.map((r) => r.status())).toEqual([200, 200, 200, 200, 200])
  await api.dispose()
})
