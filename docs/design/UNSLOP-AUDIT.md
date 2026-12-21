# Unslop audit evidence (9G)

The Unslop "signs" checklist (AI-looking interface tells) for the AskDesk web app, with the
evidence. The search-based signs come from `apps/web/scripts/unslop-audit.mjs` (run it from
`apps/web` with `node scripts/unslop-audit.mjs`); a planted probe file was caught by it, so
"no" means not found, not "not looked for". The visual signs were judged on the screenshots of
the Hallmark render run (`.hallmark/shots`, 20 screenshots at 375, 1280, 1440 and 1920 px of the
start page, login, privacy and staff tour) and the 9D chat screenshots. Date: 2026-12-22.

## Search-based signs

Scanned 42 source files in apps/web/src (tests excluded).

| Sign | Found | Where (first 3) |
|---|---|---|
| Hue gradients (bg-gradient, linear-gradient) | no | - |
| Gradient text (bg-clip-text, text-transparent) | no | - |
| Coloured glows (shadow-[...rgba], drop-shadow) | no | - |
| Blurred blobs (blur-2xl/3xl, backdrop-blur) | no | - |
| Heavy headings (font-extrabold, font-black, 800/900) | no | - |
| Uppercase tracked labels (uppercase, tracking-wide/wider/widest) | no | - |
| Negative tracking (tracking-tight/tighter) | no | - |
| Italic for emphasis (italic, <em>) | no | - |
| Emoji in the interface | no | - |
| Sparkle for AI (✨) | no | - |
| Arbitrary spacing values (m/p/gap/h/w-[Npx]) | no | - |
| Exclamation marks in shown text | no | - |
| Hype words (supercharge, seamless, unlock, magic, revolutionize) | no | - |
| Greeting headline (Welcome back) | no | - |
| "PRO", "New", "Beta" badges | no | - |
| Pulse / ping loops (animate-pulse, animate-ping) | no | - |
| transition-all | no | - |
| hover:scale | no | - |
| Animating width/height/top/left | no | - |
| Default Tailwind palette instead of tokens (slate-, blue-, purple-, ...) | no | - |

## Judged by eye (screenshots)

| Sign | Found | Evidence |
|---|---|---|
| Every element highlighted; one accent used once or twice per screen | no | one ink-green accent (`seal-*`) for the primary action, links and the source chips; everything else is the ink ramp (DESIGN.md) |
| Many near-identical text tints | no | three text roles: `ink-900`, `ink-700`, `ink-600` (DESIGN.md) |
| Glass cards, coloured shadows | no | one shadow token, hairline borders `ink-200`/`ink-300` (design-gate.test.ts "one shadow") |
| Too many sizes and weights | no | five sizes, weights 400-600 (design-gate.test.ts "five text sizes") |
| Numbers in mixed formats | no | dates in one Indian format everywhere (`formatDate`, 9D) |
| Icons in many sizes and colours | no | lucide-react only, 16 px, stroke 1.75, text colour (9D) |
| Rows with different heights; uneven card padding | no | list rows `min-h-11`; cards `p-3`/`p-4` (DESIGN.md spacing) |
| Wordy placeholders | no | "Your question", "Department code" |
| Trailing periods on labels and buttons | no | buttons and labels are short commands ("Ask", "Log in", "Send answer") |
| Fake-looking data | no | the demo is labelled fictional; the start-page example is a real demo answer with its real source |
| Pills everywhere / glowing count pills | no | two radii only: 4 px and 8 px (design-gate.test.ts) |
| Logo as a gradient tile or orb | no | the wordmark "AskDesk" in Source Serif 4; favicon a flat serif "A" |
| Pill badge above the headline; hype headline | no | start page: name, one sentence of what it does, department code, "Try the demo" |
| Three or more buttons under the hero | no | one primary (Continue to log in), one secondary (Try the demo) |
| Unsourced claims ("Trusted by 10,000+") | no | README numbers link to their report files (test_repo_hygiene.py) |
| Stock AI imagery, text baked into images | no | no decorative images; the staff tour shows real screenshots (public/tour) |
| Motion flying in from many directions | no | one fade and rise for dialogs and new answers; nothing moves under reduced motion (9D motion check: 8 moving elements, 0 when reduced) |

## Design check (Hallmark sloplint)

The final run is saved (owner-only, private) as `private/ui/sloplint-final.txt`; its summary line
is copied into docs/STATUS.md. Two waivers stay on record in `apps/web/src/index.css` with their
reasons (DECISIONS D66): 39b (the inline "Source 1" chip in the start page's example answer is
22 px tall with a 44 px tap area) and 26b (Reauth.tsx has no control of its own; it uses the
shared Button, which has pressed and disabled states).
