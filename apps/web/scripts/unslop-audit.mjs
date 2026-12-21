// 9G: evidence for docs/design/UNSLOP-AUDIT.md. For every Unslop sign that a search can find,
// list where it is in apps/web/src (tests excluded), or "not found". Run from apps/web:
//   node scripts/unslop-audit.mjs
import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative } from 'node:path'

const SRC = new URL('../src/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1')

function files(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name)
    if (statSync(path).isDirectory()) return files(path)
    return /\.(tsx?|css)$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : []
  })
}

const SIGNS = [
  ['Hue gradients (bg-gradient, linear-gradient)', /bg-gradient-|linear-gradient|radial-gradient/],
  ['Gradient text (bg-clip-text, text-transparent)', /bg-clip-text|text-transparent/],
  ['Coloured glows (shadow-[...rgba], drop-shadow)', /shadow-\[[^\]]*rgba|drop-shadow/],
  ['Blurred blobs (blur-2xl/3xl, backdrop-blur)', /\bblur-(?:xl|2xl|3xl)\b|backdrop-blur/],
  ['Heavy headings (font-extrabold, font-black, 800/900)', /font-extrabold|font-black|font-weight:\s*[89]00/],
  ['Uppercase tracked labels (uppercase, tracking-wide/wider/widest)', /\buppercase\b|tracking-wid/],
  ['Negative tracking (tracking-tight/tighter)', /tracking-tight/],
  ['Italic for emphasis (italic, <em>)', /\bitalic\b|<em>/],
  ['Emoji in the interface', /[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u],
  ['Sparkle for AI (✨)', /✨/],
  ['Arbitrary spacing values (m/p/gap/h/w-[Npx])', /\b(?:m|p|mt|mb|ml|mr|mx|my|pt|pb|pl|pr|px|py|gap|h|w)-\[\d+px\]/],
  ['Exclamation marks in shown text', />[^<{]*![^<{=]*</],
  ['Hype words (supercharge, seamless, unlock, magic, revolutionize)', /\b(?:supercharge|seamless|unlock|magic|revolutioni[sz]e)\b/i],
  ['Greeting headline (Welcome back)', /Welcome back/i],
  ['"PRO", "New", "Beta" badges', />\s*(?:PRO|New|Beta)\s*</],
  ['Pulse / ping loops (animate-pulse, animate-ping)', /animate-pulse|animate-ping/],
  ['transition-all', /transition-all/],
  ['hover:scale', /hover:scale/],
  ['Animating width/height/top/left', /transition-\[(?:width|height|top|left)|@keyframes[^}]*\b(?:width|height|top|left):/],
  ['Default Tailwind palette instead of tokens (slate-, blue-, purple-, ...)', /\b(?:text|bg|border|outline)-(?:slate|gray|zinc|blue|indigo|purple|violet|pink|green|amber|red)-\d{2,3}\b/],
]

const all = files(SRC).map((path) => ({ path: relative(SRC, path).replaceAll('\\', '/'), lines: readFileSync(path, 'utf-8').split('\n') }))
console.log(`Scanned ${all.length} source files in apps/web/src (tests excluded).\n`)
console.log('| Sign | Found | Where (first 3) |')
console.log('|---|---|---|')
for (const [name, pattern] of SIGNS) {
  const hits = []
  for (const { path, lines } of all) {
    lines.forEach((line, i) => {
      if (pattern.test(line) && !line.trim().startsWith('//') && !line.trim().startsWith('/*') && !line.trim().startsWith('*')) hits.push(`${path}:${i + 1}`)
    })
  }
  console.log(`| ${name} | ${hits.length ? `yes (${hits.length})` : 'no'} | ${hits.slice(0, 3).join(', ') || '-'} |`)
}
