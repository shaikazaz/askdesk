// npm run tour:shots — the staff-tour screenshots (9E E4) for /demo/staff-tour.
//
// Real screens of the app (a production build served by `vite preview`), every /api call
// answered from scripts/tour-fixtures.mjs: fictional data, no login, no database, no AI.
// Writes public/tour/<shot>-pc.webp and -phone.webp (WebP made by the browser's canvas).
// Run it in the Playwright image (it has the browsers):
//   docker compose --profile e2e run --rm --no-deps playwright npm run tour:shots
import { chromium } from '@playwright/test'
import { mkdirSync, writeFileSync } from 'node:fs'
import { preview } from 'vite'
import { ME, ME_NO_2FA, ROUTES } from './tour-fixtures.mjs'

const OUT = new URL('../public/tour/', import.meta.url)
const DIST = process.argv[2] ?? 'dist'
const SIZES = [
  ['pc', { width: 1280, height: 800 }, false],
  ['phone', { width: 375, height: 812 }, true],
]
export const SHOTS = [
  { name: 'documents', path: '/documents' },
  { name: 'personal-data', path: '/documents/00000000-0000-4000-8000-000000000102' },
  { name: 'approvals', path: '/approvals' },
  { name: 'escalations', path: '/escalations' },
  { name: 'insights', path: '/insights' },
  { name: 'two-factor', path: '/setup-2fa', me: ME_NO_2FA, click: 'Show the QR code' },
  { name: 'college-settings', path: '/admin/college' },
]

mkdirSync(OUT, { recursive: true })
const server = await preview({ build: { outDir: DIST }, preview: { host: '127.0.0.1', port: 4179, strictPort: true } })
const base = 'http://127.0.0.1:4179'
const browser = await chromium.launch()
try {
  for (const [size, viewport, mobile] of SIZES) {
    const context = await browser.newContext({ viewport, isMobile: mobile, hasTouch: mobile, deviceScaleFactor: 1, reducedMotion: 'reduce' })
    const convert = await context.newPage() // a blank page: canvas -> WebP, outside the app's CSP
    for (const shot of SHOTS) {
      const page = await context.newPage()
      await page.route('**/api/**', (route) => {
        const url = new URL(route.request().url())
        const path = url.pathname.replace(/^\/api/, '')
        if (path === '/me') return route.fulfill({ json: shot.me ?? ME })
        const hit = ROUTES.find(([method, re]) => method === route.request().method() && re.test(path))
        if (hit) return route.fulfill({ json: hit[2] })
        return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: 'Not found.' } } })
      })
      await page.goto(base + shot.path)
      await page.getByRole('heading', { level: 1 }).first().waitFor()
      if (shot.click) await page.getByRole('button', { name: shot.click }).click()
      await page.waitForLoadState('networkidle')
      await page.waitForTimeout(300)
      const png = await page.screenshot()
      const webp = await convert.evaluate(async (b64) => {
        const img = new Image()
        img.src = `data:image/png;base64,${b64}`
        await img.decode()
        const canvas = document.createElement('canvas')
        canvas.width = img.width
        canvas.height = img.height
        canvas.getContext('2d').drawImage(img, 0, 0)
        return canvas.toDataURL('image/webp', 0.8).split(',')[1]
      }, png.toString('base64'))
      writeFileSync(new URL(`${shot.name}-${size}.webp`, OUT), Buffer.from(webp, 'base64'))
      console.log(`tour/${shot.name}-${size}.webp`)
      await page.close()
    }
    await context.close()
  }
} finally {
  await browser.close()
  await new Promise((resolve) => server.httpServer.close(resolve))
}
