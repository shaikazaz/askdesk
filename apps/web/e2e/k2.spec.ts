// SPEC K2: installable, nothing cached, no side-scrolling.
import { expect, test } from '@playwright/test'

test('the manifest and icons are served', async ({ request }) => {
  const manifest = await request.get('/manifest.webmanifest')
  expect(manifest.ok()).toBe(true)
  const body = await manifest.json()
  expect(body.display).toBe('standalone')
  for (const icon of body.icons) {
    const file = await request.get(icon.src)
    expect(file.headers()['content-type']).toBe('image/png')
  }
})

test('pages and API answers say no-store', async ({ request }) => {
  const page = await request.get('/chat')
  expect(page.headers()['cache-control']).toBe('no-store')
  const api = await request.get('/api/health')
  expect(api.headers()['cache-control']).toBe('no-store')
  const me = await request.get('/api/me')
  expect(me.status()).toBe(401)
  expect(me.headers()['cache-control']).toBe('no-store')
})

test('the start page fits the screen', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'AskDesk', level: 1 })).toBeVisible()
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(0)
})
