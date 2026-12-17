# AskDesk design system

The look of the web app (Prompt 9D). Direction A "editorial notice board" is built; it is
**pending owner approval** (docs/DECISIONS.md D47). The tokens live in one place:
`apps/web/src/index.css` (`@theme`). Screens use Tailwind class names; the tokens re-point
those names, so a change of look is a change of tokens, not of screens.

## Idea

AskDesk answers students from official college notices. The world is paper, ink and a
rubber stamp. The chrome stays quiet; the richness goes into the answer and its sources:
serif document titles, "Source 1" slips, the highlighted sentence that supports the answer.

## Colour

| Role | Token (Tailwind name) | Value | Use |
|---|---|---|---|
| Paper (page) | `slate-50` | `#faf8f3` | page background |
| Raised surface | `white` | `#ffffff` | cards, inputs, dialogs |
| Hairline | `slate-200` / `slate-300` | `#e5dfd2` / `#cfc6b4` | borders, rules |
| Field edge | `slate-500` | `#6f6555` | input and secondary button borders (3:1 on paper) |
| Text primary | `slate-900` | `#1e1a16` | body, headings |
| Text secondary | `slate-600` / `slate-700` | `#5a5145` / `#453e35` | meta, labels |
| Accent (ink green) | `blue-700` / `blue-800` | `#1c533c` / `#164531` | primary button, links, focus ring, selection |
| Accent tint | `blue-50` / `blue-100` | `#eef5f0` / `#d8eadf` | active nav row, soft fills |
| Meaning | `green-*`, `amber-*`, `red-*`, `purple-*` | toned to paper | status only: published, warning/draft, error, verified |

Rules: one accent; colours carry meaning only; no gradients, glows or coloured shadows.
Text on paper meets WCAG AA (body 4.5:1, large text and field edges 3:1). Theme colour
(browser bar, PWA) is `#164531`.

## Type

- Interface: **IBM Plex Sans** 400 / 500 / 600 (`--font-sans`), self-hosted (`@fontsource`).
- Headings h1/h2 and document titles: **Source Serif 4** variable, weight 600 (`--font-serif`, class `font-serif`).
- Scale (Tailwind): page heading `text-3xl`, section `text-xl` / `text-lg`, body `text-base` (16px; never smaller for body), meta `text-sm`. Phone inputs stay 16px (no iOS zoom).
- Sentence case everywhere. No uppercase tracked labels, no italic for emphasis, no exclamation marks.
- Dates read "16 Jul 2025" (`formatDate`), numbers use one format.

## Spacing, radius, shadow

- 4px grid (Tailwind steps): page padding `px-4` (phone) to `px-6`; card padding `p-3`/`p-4`; gaps `gap-2` inside a group, `gap-4`+ between groups.
- Radius: controls `rounded-lg` (8px, `--radius-control`), cards `rounded-xl` (12px, `--radius-card`), badges `rounded` (4px). Nested radius = outer minus padding.
- Shadows: none on paper; dialogs use a neutral `shadow-xl` over a dark scrim.

## Components (`apps/web/src/components/ui.tsx`)

- **Button**: primary (ink green, white text), secondary (white, `slate-500` edge), ghost, danger. Min height 44px (`min-h-11`), `transition-colors` only, visible `:focus-visible` outline in the accent, a `busy` state with a spinner that stops under reduced motion.
- **Input / textarea / select**: white, `slate-500` edge, 16px text, focus outline in the accent, error text below and linked with `aria-describedby`.
- **Badge**: a ruled stamp (1px border in the meaning colour, text in the same ink, no fill).
- **Citation chip**: "Source 1 · 16 Jul 2025" slip in the answer; the Sources list repeats it with the serif title, page, and "From AY 2024-25" when the document is from an earlier academic year.
- **Dialog**: bottom sheet on phones, centred on PC; portalled to `<body>`, `#root` inert, Tab trapped, Escape closes only the top dialog, focus returns on close.
- **Lists, not tables**: staff screens (documents, queue, approvals, gaps, users) are card lists that stack on phones. The only table is the two-column retention table on /privacy, which fits at 375px.
- **Icons**: `lucide-react` only, 16px, stroke 1.75, colour of their text. No emoji in the interface.

## Motion

Only colour and opacity change on hover/press (`transition-colors`, ~150 ms, `--ease-quiet`).
No looping animation except the busy spinner; everything stops under
`prefers-reduced-motion: reduce`. Never animate width, height, top or left.

## Layout

- Phone first: one column, 375px wide without sideways scroll (`html, body { overflow-x: clip }`, long names wrap with `.break-anywhere`).
- PC: sidebar 256px (`w-64`) + content capped: `max-w-3xl` for chat and reading screens, `max-w-4xl` for staff lists, `max-w-5xl` for Insights, `max-w-6xl` for the start page.
- Touch targets at least 44×44px; Playwright checks both sizes (375×812 and 1280×800).

## Direction B (not built)

"Modern minimal": cool graphite neutrals (`#f7f8fa` … `#121820`), ink-blue accent
(`#1f3f93`), IBM Plex Sans for headings too. Screenshots: `private/ui/b-modern-minimal/`,
side by side with A in `private/ui/compare.html`.
