// Draws the AskDesk app icons (SPEC K2: installable to the home screen) without any
// extra package: shapes are drawn with anti-aliased distance functions and saved as PNG
// with Node's zlib. Run inside the web container:  node scripts/make-icons.mjs
//
// Design: a blue rounded square with a white speech bubble holding a blue check mark
// ("questions answered, checked against sources").
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { crc32, deflateSync } from 'node:zlib'

const OUT = join(dirname(fileURLToPath(import.meta.url)), '..', 'public', 'icons')
const BLUE = [30, 58, 138] // #1e3a8a (theme colour)
const WHITE = [255, 255, 255]

const clamp = (v) => Math.min(1, Math.max(0, v))

function roundedBox(x, y, cx, cy, hw, hh, r) {
  const qx = Math.abs(x - cx) - hw + r
  const qy = Math.abs(y - cy) - hh + r
  return Math.hypot(Math.max(qx, 0), Math.max(qy, 0)) + Math.min(Math.max(qx, qy), 0) - r
}

function segment(x, y, ax, ay, bx, by) {
  const px = x - ax
  const py = y - ay
  const dx = bx - ax
  const dy = by - ay
  const t = clamp((px * dx + py * dy) / (dx * dx + dy * dy))
  return Math.hypot(px - dx * t, py - dy * t)
}

function triangle(x, y, [a, b, c]) {
  // Signed distance: negative inside.
  const edges = [
    [a, b],
    [b, c],
    [c, a],
  ]
  let d = Infinity
  let inside = true
  for (const [[ax, ay], [bx, by]] of edges) {
    d = Math.min(d, segment(x, y, ax, ay, bx, by))
    const cross = (bx - ax) * (y - ay) - (by - ay) * (x - ax)
    if (cross < 0) inside = false
  }
  return inside ? -d : d
}

// Coverage of a shape with signed distance d (in icon units) at `size` pixels.
const cover = (d, size) => clamp(0.5 - d * size)

function draw(size, { maskable = false } = {}) {
  const pixels = Buffer.alloc(size * size * 4)
  // Maskable icons are cropped to a circle by Android: keep the drawing inside 70 %.
  const scale = maskable ? 0.7 : 1
  const off = (1 - scale) / 2
  for (let py = 0; py < size; py++) {
    for (let px = 0; px < size; px++) {
      const ux = (px + 0.5) / size
      const uy = (py + 0.5) / size
      // background
      const bg = maskable ? 1 : cover(roundedBox(ux, uy, 0.5, 0.5, 0.5, 0.5, 0.22), size)
      // drawing coordinates (scaled for maskable)
      const x = (ux - off) / scale
      const y = (uy - off) / scale
      const s = size * scale
      const bubble = Math.max(
        cover(roundedBox(x, y, 0.5, 0.45, 0.31, 0.23, 0.11), s),
        cover(triangle(x, y, [[0.3, 0.6], [0.47, 0.6], [0.27, 0.83]]), s),
      )
      const check = Math.min(
        cover(segment(x, y, 0.36, 0.45, 0.46, 0.55) - 0.045, s),
        1,
      )
      const check2 = cover(segment(x, y, 0.46, 0.55, 0.65, 0.35) - 0.045, s)
      const tick = Math.max(check, check2) * bubble
      let color = BLUE.map((c, i) => c * (1 - bubble) + WHITE[i] * bubble)
      color = color.map((c, i) => c * (1 - tick) + BLUE[i] * tick)
      const at = (py * size + px) * 4
      pixels[at] = Math.round(color[0])
      pixels[at + 1] = Math.round(color[1])
      pixels[at + 2] = Math.round(color[2])
      pixels[at + 3] = Math.round(255 * bg)
    }
  }
  return pixels
}

function chunk(type, data) {
  const head = Buffer.alloc(8)
  head.writeUInt32BE(data.length, 0)
  head.write(type, 4, 'ascii')
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(Buffer.concat([head.subarray(4), data])) >>> 0, 0)
  return Buffer.concat([head, data, crc])
}

export function png(size, rgba) {
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(size, 0)
  ihdr.writeUInt32BE(size, 4)
  ihdr[8] = 8 // bit depth
  ihdr[9] = 6 // RGBA
  const rows = Buffer.alloc(size * (size * 4 + 1))
  for (let y = 0; y < size; y++) {
    rows[y * (size * 4 + 1)] = 0 // filter: none
    rgba.copy(rows, y * (size * 4 + 1) + 1, y * size * 4, (y + 1) * size * 4)
  }
  return Buffer.concat([
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
    chunk('IHDR', ihdr),
    chunk('IDAT', deflateSync(rows, { level: 9 })),
    chunk('IEND', Buffer.alloc(0)),
  ])
}

const ICONS = [
  ['icon-192.png', 192, {}],
  ['icon-512.png', 512, {}],
  ['icon-maskable-512.png', 512, { maskable: true }],
  // iOS adds its own rounded corners and shows transparency as black: full square.
  ['apple-touch-icon.png', 180, { maskable: true }],
]

mkdirSync(OUT, { recursive: true })
for (const [name, size, options] of ICONS) {
  writeFileSync(join(OUT, name), png(size, draw(size, options)))
  console.log(`wrote public/icons/${name} (${size}x${size})`)
}
