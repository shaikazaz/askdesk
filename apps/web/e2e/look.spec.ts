// 9D: the look on phone + PC. A visual smoke run (screenshots kept as a CI artifact in
// e2e-screenshots/, never committed), an axe WCAG 2.1 A/AA check of the main screens, and
// WE5: a very long document title and file name wrap instead of pushing the page sideways.
import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page, type TestInfo } from '@playwright/test'
import { STAFF_EMAIL, expectNoSideScroll, expectTouchTargets, logIn, openMenu, uniqueWord } from './helpers'
import { makePdf } from './pdf'

async function shot(page: Page, info: TestInfo, name: string) {
  await page.screenshot({ path: `e2e-screenshots/${info.project.name}/${name}.png` })
}

async function expectAccessible(page: Page, screen: string) {
  // 9D dialogs fade in (180 ms): axe measured contrast mid-fade on a slow runner (CI, 9F) and
  // saw half-transparent text. Measure the finished screen; looping animations are skipped.
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter((a) => a.effect?.getTiming().iterations !== Infinity)
        .map((a) => a.finished.catch(() => undefined)),
    ),
  )
  const result = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()
  const problems = result.violations.map(
    (v) => `${screen}: ${v.id} (${v.impact}) at ${v.nodes.map((n) => n.target.join(' ')).join(' | ')}`,
  )
  expect(problems, 'axe WCAG A/AA violations').toEqual([])
}

test('login and chat pass axe and fit the screen', async ({ page }, info) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'AskDesk', level: 1 })).toBeVisible()
  await expectNoSideScroll(page)
  await expectAccessible(page, 'login')
  await expectTouchTargets(page)
  await shot(page, info, 'login')

  await page.goto('/demo')
  await page.getByRole('button', { name: 'Start the demo' }).click()
  await expect(page).toHaveURL(/\/chat$/)
  await expect(page.getByLabel('Your question')).toBeVisible()
  await expectAccessible(page, 'chat')
  await shot(page, info, 'chat-empty')

  await page.getByLabel('Your question').fill('What time should I reach the examination hall?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  const answer = page.getByRole('article', { name: 'Answer' })
  await expect(answer.getByText('This is a fake answer')).toBeVisible()
  await expect(answer.getByRole('button', { name: 'Copy answer' })).toBeVisible()
  await expect(answer.getByText(/^Answered \d{1,2} \w{3} \d{4}$/)).toBeVisible()
  await expectTouchTargets(page)
  await expectNoSideScroll(page)
  await expectAccessible(page, 'chat answer')
  await shot(page, info, 'chat-answer')

  await answer.locator('[data-inline-chip]').first().click()
  const viewer = page.getByRole('dialog', { name: 'Source 1' })
  await expect(viewer.locator('blockquote')).toBeVisible()
  await expectAccessible(page, 'source viewer')
  await shot(page, info, 'source')
  // WE4: Tab stays in the dialog; Escape closes it
  for (let i = 0; i < 6; i++) await page.keyboard.press('Tab')
  expect(await viewer.evaluate((el) => el.contains(document.activeElement))).toBe(true)
  await page.keyboard.press('Escape')
  await expect(viewer).toBeHidden()
})

test('long document names wrap on the documents screens (WE5)', async ({ page }, info) => {
  const word = uniqueWord()
  // one 200-character "word": no spaces to break at
  const title = `Notification${word}${'RevisedExaminationScheduleForAllBranches'.repeat(4)}`.slice(0, 200)
  await logIn(page, STAFF_EMAIL)
  await openMenu(page, 'Documents')
  await expect(page.getByRole('heading', { name: 'Documents' })).toBeVisible()

  await page.getByRole('button', { name: 'Upload' }).click()
  const dialog = page.getByRole('dialog', { name: 'Upload a document' })
  await dialog.getByLabel(/File \(PDF/).setInputFiles({
    name: `${title}.pdf`,
    mimeType: 'application/pdf',
    buffer: makePdf([`${word} examination schedule for all branches of the college.`, 'Exams start at ten in the morning.']),
  })
  await dialog.getByLabel('Title').fill(title)
  await dialog.getByLabel('Document date').fill('2026-07-01')
  await dialog.getByRole('button', { name: 'Upload' }).click()

  await expect(page.getByRole('heading', { name: title })).toBeVisible()
  await expectNoSideScroll(page)
  await expectAccessible(page, 'document detail')
  await shot(page, info, 'document-detail')

  await openMenu(page, 'Documents')
  await expect(page.getByText(title, { exact: true }).first()).toBeVisible()
  await expectNoSideScroll(page)
  await expectTouchTargets(page)
  await expectAccessible(page, 'documents')
  await shot(page, info, 'documents')
})

// 9D 9C.4a: small motion with a purpose, and none at all under "reduce motion".
async function movingElements(page: Page): Promise<string[]> {
  return page.evaluate(() =>
    [...document.querySelectorAll('*')]
      .filter((el) => {
        const s = getComputedStyle(el)
        const longest = (v: string) => Math.max(...v.split(',').map((x) => parseFloat(x) || 0))
        return (s.animationName !== 'none' && longest(s.animationDuration) > 0.01) || longest(s.transitionDuration) > 0.01
      })
      .map((el) => `${el.tagName.toLowerCase()} ${getComputedStyle(el).animationName}`),
  )
}

async function openExampleSource(page: Page) {
  await page.goto('/demo')
  await page.getByRole('button', { name: 'Start the demo' }).click()
  await page.getByLabel('Your question').fill('What time should I reach the examination hall?')
  await page.getByRole('button', { name: 'Ask', exact: true }).click()
  await page.locator('[data-inline-chip]').first().click()
  await expect(page.getByRole('dialog', { name: 'Source 1' }).locator('mark')).toBeVisible()
}

test('dialogs fade in and the supporting sentence is marked briefly', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await openExampleSource(page)
  const moving = await movingElements(page)
  expect(moving).toContain('div rise-in')
  expect(moving).toContain('mark mark-in')
})

test('nothing moves when the phone asks for reduced motion', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await openExampleSource(page)
  expect(await movingElements(page)).toEqual([])
})
