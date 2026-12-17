# Not-AI-generated gate (Prompt 9D, 9C.0)

Owner's rule: the website must never look AI-generated. Each point below says what was checked,
where, and the evidence. Screenshots are in `private/ui/` on the owner's laptop (git-ignored):
`before/` is the app at commit fa8c27f (before 9D), `after/` is the app now, both with the same
fictional data (every `/api` call answered from fixtures; no real accounts or documents).
Automatic checks: `apps/web/src/design-gate.test.ts` (Vitest), `apps/web/e2e/look.spec.ts`
(Playwright: axe, motion, long names), Hallmark sloplint.

Checked on 2026-12-17. Pages: start, login, signup, privacy, chat (empty, answer, source),
documents, document detail, escalations, escalation detail, approvals, verified answers,
knowledge gaps, insights, glossary, my questions, security, devices, users; phone 375x812 and PC 1280x800.

## Visual

| # | Point | Result | Evidence |
|---|---|---|---|
| V1 | No purple/indigo/violet main colour, no gradients, glow, glass, blur, blobs, sparkles or AI icons | Pass | Accent is ink green `#164531`; `design-gate.test.ts` "one shadow and no gradients, glows or blur" (the chat composer's backdrop blur was removed); no robot/brain/wand/sparkle icons (lucide thumbs, copy, check, arrow only); `after/*.png` |
| V2 | Not the default Tailwind look: no indigo-500/blue-600 primary; radius and shadow from tokens; at most 2 radius sizes and 1 shadow | Pass | Tailwind's palette is switched off (`--color-*: initial`); test "Tailwind's own colours are off"; test "two corner sizes" (4 px and 8 px; the busy spinner is a circle); test "one shadow" (`shadow-lg` on dialogs); `before/documents-pc.png` vs `after/documents-pc.png` |
| V3 | No centred hero + two buttons + three feature cards; the start page leads with a real chat answer, then how it works | Pass | Split hero: name, one sentence, department field and the demo button on the left; on the right the chat's own components (`AnswerMarkdown`, `SourcesList`) render the demo's real answer and its source, and "Source 1" opens the real sentence (auth.test "the start page example is the chat answer itself"); "How it works" in 3 steps; "Why you can trust an answer" as a ruled list, not a second row of cards; `after/start-pc.png`, `after/start-phone.png` |
| V4 | Serif for headings and answers, sans for UI, at most 5 sizes, 55-75 characters for answer text, tabular numbers | Pass | Source Serif 4 for h1/h2, document titles and answers; IBM Plex Sans for UI; test "five text sizes" (14/16/20/30/48 px); answers `max-w-[68ch]`; `font-variant-numeric: tabular-nums` on body; `after/chat-answer` shots in `private/ui/a-editorial/` |
| V5 | One icon set, same stroke, icons only where they help | Pass | lucide-react only (16 px, stroke 1.75): thumbs on feedback, copy/check on "Copy answer", check on "Saved", arrow on "All documents"; no emoji (gate test) |
| V6 | Designed details: citations as numbered footnotes with date and page; stamp-style "Verified" and "Changed later"; Indian dates; spacing grid | Pass | "Source 1 15 Jun 2026" slips and a Sources list with title, date, page and "From AY" (chat9d.test); badges are ruled stamps (ui.tsx `Badge`); all dates "17 Dec 2026" (`formatDate`, new `formatDay` replaced three `toLocaleDateString()` calls that printed 15/12/2026); spacing in 4 px steps (half steps removed; one 2 px optical nudge on the success icon) |
| V7 | Images: only real screenshots of the app; no stock or AI images | Pass | The app ships no images except the favicon and app icons; the start page example is live markup, not a picture |
| V8 | A simple wordmark and favicon made from the type | Pass after a fix | "AskDesk" set in Source Serif 4. The favicon was a chat bubble with a tick (a banned "chat-bubble logo"); it is now a serif "A" in paper white on ink green, drawn as a path (`public/favicon.svg`), and the PWA icons were rendered from it (`public/icons/`) |

## Words

| # | Point | Result | Evidence |
|---|---|---|---|
| W1 | Banned words (seamless, effortless, empower, unlock, revolutionize, supercharge, cutting-edge, next-gen, leverage, harness, elevate, delve, "in today's fast-paced world", "Welcome to AskDesk!", "Your AI-powered assistant", "Ask me anything") | Pass | `design-gate.test.ts` "no AI-sounding words in the interface" (every non-test source file) and "the README follows the same rules" (runs in CI, where the README is checked out) |
| W2 | No exclamation marks in system text, no emoji in UI text | Pass | Gate test "no exclamation marks and no emoji" found and removed "Nothing here. Well done!" (staff queue, now "No questions in this list.") |
| W3 | Plain, specific words like a college office | Pass | "Answers from your college’s official documents, with sources."; "Department code" instead of "Workspace code"; "Search the documents instead" instead of "Not my question"; "A coordinator has your question"; "1 sentence removed: its source didn't support it." |

## Checks

| # | Point | Result | Evidence |
|---|---|---|---|
| C1 | Hallmark sloplint on every page: 0 FAIL and 0 WARN | Pass | Static tier on all 44 files of `apps/web/src` plus the render tier on /, login, signup and privacy (pages behind login can't be rendered by sloplint; their files are in the static tier): before 14 FAIL, 2 REFLEX, 22 WARN; after 0 FAIL, 0 REFLEX, 0 WARN, 3 waivers on record in `index.css` (26b Reauth uses the shared Button; 39b the inline "Source 1" chip has a 44 px tap area). Output: `private/ui/sloplint-before.txt`, `private/ui/sloplint-after.txt` |
| C2 | Unslop audit (signs checklist) on start, chat, login, documents: every sign absent | Pass | Audit list in the 9D REPORT; each sign found was fixed (emoji, uppercase labels, default palette, equal-card rows, dead band under the hero, wordy placeholder, dot-joined meta, glued arrow, uneven note line heights, faint field edges, lower-cased section names) |
| C3 | Before/after screenshots (phone + PC) of every changed page, and the A/B compare page | Pass | `private/ui/before/` and `private/ui/after/` (17 pages x 2 sizes each); `private/ui/compare.html` (A built, B screenshots) |
| C4 | Motion: small, purposeful, off under reduced motion | Pass | Playwright look.spec "dialogs fade in and the supporting sentence is marked briefly" and "nothing moves when the phone asks for reduced motion" (checked locally in Edge first: 8 moving elements normally, 0 with reduced motion) |
