# AskDesk design system

The look of the web app (Prompt 9D). Direction A "editorial notice board" is built; it is
**pending owner approval** (docs/DECISIONS.md D47). The tokens live in one place:
`apps/web/src/index.css` (`@theme`). Tailwind's own colours are switched off
(`--color-*: initial`): every colour class names an AskDesk token (`ink-*`, `seal-*`, `ok-*`,
`warn-*`, `danger-*`, `verified-*`), so a change of look is a change of tokens, not of screens.
`src/design-gate.test.ts` keeps the limits below true.

## Idea

AskDesk answers students from official college notices. The world is paper, ink and a
rubber stamp. The chrome stays quiet; the richness goes into the answer and its sources:
serif document titles, "Source 1" slips, the highlighted sentence that supports the answer.

## Colour

| Role | Token | Value | Use |
|---|---|---|---|
| Paper (page) | `ink-50` | `#faf8f3` | page background |
| Raised surface | `white` | `#fffefb` | cards, inputs, dialogs |
| Hairline | `ink-200` / `ink-300` | `#e5dfd2` / `#cfc6b4` | borders, rules |
| Field edge | `ink-500` | `#6f6555` | input and secondary button borders (5:1 on white) |
| Text primary | `ink-900` | `#1e1a16` | body, headings |
| Text secondary | `ink-600` / `ink-700` | `#5a5145` / `#453e35` | meta, labels |
| Accent (ink green) | `seal-700` / `seal-800` | `#1c533c` / `#164531` | primary button, links, focus ring, selection |
| Accent tint | `seal-50` / `seal-100` | `#eef5f0` / `#d8eadf` | active nav row, soft fills |
| Meaning | `ok-*`, `warn-*`, `danger-*`, `verified-*`, `draft-700` | toned to paper | status only: published, warning, error, verified; a draft is a dashed warm-grey badge (`draft-700`, 9G), never verified's purple |

Rules: one accent; colours carry meaning only; no gradients, glows or coloured shadows.
Text on paper meets WCAG AA (body 4.5:1, large text and field edges 3:1). Theme colour
(browser bar, PWA) is `#164531`.

## Type

- Interface: **IBM Plex Sans** 400 / 500 / 600 (`--font-sans`), self-hosted (`@fontsource`).
- Headings h1/h2, document titles and answers: **Source Serif 4** variable (`--font-serif`, class `font-serif`); answers are at most 68 characters a line.
- Five sizes only: 14 px `text-sm` (meta), 16 px `text-base` (body, inputs: no iOS zoom), 20 px `text-xl` (section heads, dialog titles), 30 px `text-3xl` (page headings), 48 px `text-5xl` (the name on the login page).
- Figures are tabular everywhere (`font-variant-numeric: tabular-nums` on body).
- Sentence case everywhere. No uppercase tracked labels, no italic for emphasis, no exclamation marks.
- Dates read "16 Jul 2025" (`formatDate`), numbers use one format.

## Spacing, radius, shadow

- 4px grid (Tailwind steps): page padding `px-4` (phone) to `px-6`; card padding `p-3`/`p-4`; gaps `gap-2` inside a group, `gap-4`+ between groups.
- Two corner sizes: 4 px `rounded` (badges, chips, highlighted text) and 8 px `rounded-lg` (controls, cards, dialogs, bubbles). The busy spinner is a circle.
- One shadow: `shadow-lg` on dialogs, over a dark scrim. Nothing else casts a shadow; no blur.

## Components (`apps/web/src/components/ui.tsx`)

- **Button**: primary (ink green, white text), secondary (white, `ink-500` edge), ghost, danger. Min height 44px (`min-h-11`), colour and press-scale transitions only, visible `:focus-visible` outline in the accent, a `busy` state with a spinner that stops under reduced motion.
- **Input / textarea / select**: white, `ink-500` edge, 16px text, focus outline in the accent, error text below and linked with `aria-describedby`.
- **Badge**: a ruled stamp (1px border in the meaning colour, text in the same ink, no fill).
- **Meta lines** use commas, never middle dots: "15 Jun 2026, page 1". Dates are written "17 Dec 2026" everywhere.
- **Citation chip**: "Source 1 16 Jul 2025" slip (name: "Source 1 from <title>, <date>, page N") in the answer; the Sources list repeats it with the serif title, page, and "From AY 2024-25" when the document is from an earlier academic year.
- **Dialog**: bottom sheet on phones, centred on PC; portalled to `<body>`, `#root` inert, Tab trapped, Escape closes only the top dialog, focus returns on close.
- **Lists, not tables**: documents and past chats are card lists that stack on phones. The only table is the two-column retention table on /privacy, which fits at 375px.
- **Icons**: `lucide-react` only, 16px, stroke 1.75, colour of their text. No emoji in the interface.

## Motion

Small and purposeful, 150-250 ms, one easing (`--ease-quiet`), CSS only (no inline styles: CSP):
- hover: colour change; press: buttons scale to 0.98;
- dialogs fade in and rise 8 px (`animate-fade-in`, `animate-rise-in`); the supporting sentence in a source flashes once (`animate-mark-in`);
- the streamed draft: only the newest chunk fades in; the status line reads "Searching the documents…" then "Writing the answer and checking the sources…";
- loading lists show static skeleton rows; "Copied" and "Saved" show a check mark.
No looping animation except the busy spinner; everything stops under
`prefers-reduced-motion: reduce` (checked by Playwright). Never animate width, height, top or left.

## Layout

- Phone first: one column, 375px wide without sideways scroll (`html, body { overflow-x: clip }`, long names wrap with `.break-anywhere`).
- PC: sidebar 256px (`w-64`) + content capped: `max-w-3xl` for chat and reading screens, `max-w-4xl` for document lists.
- One menu for everybody: Ask, Past chats, Documents, Account, and Log out below it (D101).
- The chat: a new question moves to the top of the screen and its answer grows below it. Nothing else moves the page. The question box stays at the bottom, with Stop in place of Ask while an answer is written.
- Touch targets at least 44×44px; Playwright checks both sizes (375×812 and 1280×800).

## Direction B (not built)

"Modern minimal": cool graphite neutrals (`#f7f8fa` … `#121820`), ink-blue accent
(`#1f3f93`), IBM Plex Sans for headings too. (Built only as screenshots, made before the token rename.) Screenshots: `private/ui/b-modern-minimal/`,
side by side with A in `private/ui/compare.html`.
