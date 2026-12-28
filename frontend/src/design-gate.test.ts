// 9D 9C.0 "never looks AI-generated" gate, as a test so it stays true: the words students
// read, and the few visual limits DESIGN.md sets (two radii, one shadow, five text sizes, no
// gradients, glows or blur). Scans every non-test source file, and the README when present.
/// <reference types="node" />
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'
import { describe, expect, it } from 'vitest'

const SRC = join(__dirname)
const README = join(__dirname, '..', '..', 'README.md')

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return name === 'api' ? [] : files(path) // api/schema.d.ts is generated
    return /\.(tsx?|css)$/.test(name) && !/\.test\.tsx?$/.test(name) && !name.endsWith('.d.ts') ? [path] : []
  })
}

const SOURCES = files(SRC).map((path) => ({ path: relative(SRC, path).replaceAll('\\', '/'), text: readFileSync(path, 'utf-8') }))

// Words students read: JSX text and string literals (comments are not shown to anyone).
function shownText(text: string): string {
  const noComments = text.replace(/\/\*[\s\S]*?\*\//g, ' ').replace(/(^|[^:])\/\/.*$/gm, '$1')
  const strings = [...noComments.matchAll(/'([^'\n]*)'|"([^"\n]*)"|`([^`]*)`|>([^<>{}]+)</g)].map(
    (m) => m[1] ?? m[2] ?? m[3] ?? m[4] ?? '',
  )
  return strings.join('\n')
}

const BANNED = [
  'seamless',
  'effortless',
  'empower',
  'unlock',
  'revolutioni',
  'supercharge',
  'cutting-edge',
  'next-gen',
  'leverage',
  'harness',
  'elevate',
  'delve',
  "in today's fast-paced world",
  'welcome to askdesk',
  'ai-powered assistant',
  'ask me anything',
]

describe('words (9D 9C.0)', () => {
  it('no AI-sounding words in the interface', () => {
    const hits = SOURCES.flatMap(({ path, text }) => {
      const shown = shownText(text).toLowerCase()
      return BANNED.filter((w) => shown.includes(w)).map((w) => `${path}: "${w}"`)
    })
    expect(hits).toEqual([])
  })

  it('no exclamation marks and no emoji in interface text', () => {
    const hits = SOURCES.flatMap(({ path, text }) =>
      shownText(text)
        .split('\n')
        .filter((line) => /[A-Za-z0-9.)]!(\s|$)/.test(line) || /\p{Extended_Pictographic}/u.test(line))
        .map((line) => `${path}: ${line.trim().slice(0, 60)}`),
    )
    expect(hits).toEqual([])
  })

  it('the checks themselves catch a bad string (negative)', () => {
    const bad = shownText(`const t = 'Unlock seamless answers!'\nconst e = <p>Hi 👋</p>`)
    expect(BANNED.some((w) => bad.toLowerCase().includes(w))).toBe(true)
    expect(/[A-Za-z0-9.)]!(\s|$)/.test(bad)).toBe(true)
    expect(/\p{Extended_Pictographic}/u.test(bad)).toBe(true)
  })

  it('the README follows the same rules (when it exists)', () => {
    if (!existsSync(README)) return // the dev web container mounts frontend only; CI has the repo
    const readme = readFileSync(README, 'utf-8').toLowerCase()
    expect(BANNED.filter((w) => readme.includes(w))).toEqual([])
    expect(/\p{Extended_Pictographic}/u.test(readme)).toBe(false)
  })
})

describe('look (9D 9C.0, DESIGN.md)', () => {
  const classes = (re: RegExp) =>
    [...new Set(SOURCES.flatMap(({ text }) => [...text.matchAll(re)].map((m) => m[0])))].sort()

  it('a draft is not shown in the verified colour, and no unused radius token (9G)', () => {
    const css = readFileSync(`${SRC}/index.css`, 'utf-8')
    expect(css).not.toMatch(/--radius-card/)
    const badgeTones = readFileSync(`${SRC}/documents/api.ts`, 'utf-8')
    expect(badgeTones).toMatch(/draft: 'draft'/)
  })

  it('two corner sizes: 4 px (rounded) and 8 px (rounded-lg); a circle only for the spinner', () => {
    const allowed = ['rounded', 'rounded-bl', 'rounded-br', 'rounded-full', 'rounded-lg', 'rounded-t-lg']
    expect(classes(/\brounded(?:-[a-z0-9]+)*\b/g).filter((c) => !allowed.includes(c))).toEqual([])
    const circles = SOURCES.filter(({ text }) => text.includes('rounded-full')).map(({ path }) => path)
    expect(circles).toEqual(['components/ui.tsx'])
  })

  it('one shadow (dialogs) and no gradients, glows or blur', () => {
    expect(classes(/\bshadow(?:-[a-z0-9]+)?\b(?![-:])/g).filter((c) => c !== 'shadow-lg')).toEqual([])
    const fx = SOURCES.filter(({ text }) => /gradient|backdrop-blur|\bblur-|drop-shadow|glow/.test(shownText(text)))
    expect(fx.map(({ path }) => path)).toEqual([])
  })

  it('five text sizes: 14, 16, 20, 30 and 48 px', () => {
    expect(classes(/\btext-(?:xs|sm|base|lg|xl|[2-9]xl)\b/g)).toEqual([
      'text-3xl',
      'text-5xl',
      'text-base',
      'text-sm',
      'text-xl',
    ])
  })

  it("Tailwind's own colours are off: every colour class is an AskDesk token", () => {
    const tw = /\b(?:bg|text|border|outline|ring|fill|stroke|decoration)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)-\d{2,3}\b/g
    expect(classes(tw)).toEqual([])
  })
})
