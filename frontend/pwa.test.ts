// SPEC K2: installable to the home screen, and nothing cached offline.
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'

const ROOT = import.meta.dirname
const read = (path: string) => readFileSync(join(ROOT, path), 'utf-8')
const manifest = JSON.parse(read('public/manifest.webmanifest'))

function pngSize(path: string): [number, number] {
  const bytes = readFileSync(join(ROOT, 'public', path))
  expect(bytes.subarray(0, 8)).toEqual(Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]))
  return [bytes.readUInt32BE(16), bytes.readUInt32BE(20)]
}

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return sourceFiles(path)
    return /\.(ts|tsx)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : []
  })
}

describe('web manifest', () => {
  it('has what browsers need to install the app', () => {
    expect(manifest).toMatchObject({
      name: 'AskDesk',
      short_name: 'AskDesk',
      start_url: '/',
      scope: '/',
      display: 'standalone',
      theme_color: '#164531', // 9D: the ink-green accent (DESIGN.md)
    })
  })

  it('lists 192 and 512 px icons and a maskable one, and the files match their sizes', () => {
    const sizes = manifest.icons.map((i: { sizes: string; purpose: string }) => `${i.sizes} ${i.purpose}`)
    expect(sizes).toEqual(expect.arrayContaining(['192x192 any', '512x512 any', '512x512 maskable']))
    for (const icon of manifest.icons) {
      const [w, h] = pngSize(icon.src)
      expect(`${w}x${h}`).toBe(icon.sizes)
      expect(icon.type).toBe('image/png')
    }
  })
})

describe('index.html', () => {
  const html = read('index.html')

  it('links the manifest, the icons and the theme colour', () => {
    expect(html).toContain('<link rel="manifest" href="/manifest.webmanifest" />')
    expect(html).toContain('<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png" />')
    expect(pngSize('icons/apple-touch-icon.png')).toEqual([180, 180])
    expect(existsSync(join(ROOT, 'public/favicon.svg'))).toBe(true)
    expect(html).toContain(`<meta name="theme-color" content="${manifest.theme_color}" />`)
  })

  it('uses the phone viewport with safe areas', () => {
    expect(html).toContain('width=device-width, initial-scale=1.0, viewport-fit=cover')
  })
})

describe('no offline caching of logged-in pages', () => {
  it('registers no service worker', () => {
    for (const file of sourceFiles(join(ROOT, 'src'))) {
      expect(readFileSync(file, 'utf-8'), file).not.toMatch(/serviceWorker|caches\.open/)
    }
    expect(readdirSync(join(ROOT, 'public')).filter((n) => /^(sw|service-worker).*\.js$/.test(n))).toEqual([])
  })

  it('the dev and preview servers send Cache-Control: no-store', () => {
    const config = read('vite.config.ts')
    expect(config).toContain("export const NO_STORE_HEADERS = { 'Cache-Control': 'no-store' }")
    // dev server: no-store only; preview (e2e): no-store + the security headers (SPEC I2)
    expect(config.match(/headers: NO_STORE_HEADERS,/g)).toHaveLength(1)
    expect(config).toContain('headers: { ...NO_STORE_HEADERS, ...webSecurityHeaders(cspMode) }')
  })
})
