import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { AnswerMarkdown, linkMarkers } from './AnswerMarkdown'
import type { Citation } from './ask'

const CITE: Citation = {
  n: 1,
  marker: 'S1',
  chunk_id: 'c1',
  document_id: 'd1',
  title: 'Exam rules',
  doc_date: '2025-07-16',
  page: 3,
  section: null,
  is_ocr: false,
}

describe('AnswerMarkdown', () => {
  it('turns known [S#] markers into chips that open the source', async () => {
    const onOpen = vi.fn()
    render(<AnswerMarkdown text="Exams start on 5 January [S1]." citations={[CITE]} onOpen={onOpen} />)
    await userEvent.click(screen.getByRole('button', { name: 'Source 1 from Exam rules, 16 Jul 2025, page 3' }))
    expect(onOpen).toHaveBeenCalledWith(CITE)
  })

  it('a chip shows the document date and, when known, that a later document changed it (7.7)', () => {
    const old = { ...CITE, changed_by: { title: 'Circular 15', doc_date: '2026-12-11' } }
    render(<AnswerMarkdown text="Classes start on 25 January [S1]." citations={[old]} onOpen={() => undefined} />)
    const chip = screen.getByRole('button', {
      name: 'Source 1 from Exam rules, 16 Jul 2025, page 3. Changed later by Circular 15 (11 Dec 2026)',
    })
    // 9D: on screen "Source 1" and the date; the date copy is hidden from screen readers
    // (they already hear it in the name)
    expect(chip).toHaveTextContent(/^Source 1/)
    expect(within(chip).getByText('16 Jul 2025')).toHaveAttribute('aria-hidden', 'true')
    expect(chip).toHaveAttribute('title', 'Changed later by Circular 15 (11 Dec 2026)')
  })

  it('leaves unknown markers as plain text', () => {
    expect(linkMarkers('A [S1] B [S7]', new Set([1]))).toBe('A [S1](#cite-1) B [S7]')
    render(<AnswerMarkdown text="Something [S7]." citations={[CITE]} onOpen={() => undefined} />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.getByText('Something [S7].')).toBeInTheDocument()
  })

  it('shows a table with its columns and working source chips (D108)', async () => {
    const onOpen = vi.fn()
    const text = 'The stages:\n\n| Stage | Start |\n|---|---|\n| I | **January** [S1] |\n| II | <b>June</b> |\n\nAfter it.'
    const { container } = render(<AnswerMarkdown text={text} citations={[CITE]} onOpen={onOpen} />)
    expect(screen.getAllByRole('columnheader').map((h) => h.textContent)).toEqual(['Stage', 'Start'])
    expect(screen.getAllByRole('row')).toHaveLength(3)
    expect(screen.getByText('After it.')).toBeInTheDocument()
    expect(container.querySelector('td b')).toBeNull()
    await userEvent.click(within(screen.getByRole('table')).getByRole('button'))
    expect(onOpen).toHaveBeenCalledWith(CITE)
  })

  it('a line with a bar in it is no table', () => {
    render(<AnswerMarkdown text="Open 9 | 5 daily." citations={[]} onOpen={() => undefined} />)
    expect(screen.queryByRole('table')).toBeNull()
  })

  it('never renders raw HTML (XSS) or images', () => {
    const evil =
      'Hi <img src=x onerror="alert(1)"> <script>alert(2)</script> <b>bold</b>\n\n![tracker](https://evil.example/x.png)'
    const { container } = render(<AnswerMarkdown text={evil} citations={[]} onOpen={() => undefined} />)
    expect(container.querySelector('img')).toBeNull()
    expect(container.querySelector('script')).toBeNull()
    expect(container.querySelector('b')).toBeNull()
    expect(container.innerHTML).not.toContain('onerror')
  })

  it('drops javascript: links and opens web links safely', () => {
    const { container } = render(
      <AnswerMarkdown
        text="[click](javascript:alert(1)) and [site](https://example.edu/notice)"
        citations={[]}
        onOpen={() => undefined}
      />,
    )
    const links = container.querySelectorAll('a')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'https://example.edu/notice')
    expect(links[0]).toHaveAttribute('rel', 'noopener noreferrer nofollow')
    expect(container.innerHTML).not.toContain('javascript:')
  })

  it('keeps mailto links; drops data:, vbscript: and disguised javascript: links (I1)', () => {
    const { container } = render(
      <AnswerMarkdown
        text={
          '[mail](mailto:office@college.edu) [d](data:text/html,<script>alert(1)</script>) ' +
          '[v](vbscript:msgbox(1)) [j](JaVaScRiPt:alert(1)) [t](java%0ascript:alert(1)) ' +
          '[rel](/relative/path)'
        }
        citations={[]}
        onOpen={() => undefined}
      />,
    )
    const links = container.querySelectorAll('a')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAttribute('href', 'mailto:office@college.edu')
    expect(container.innerHTML.toLowerCase()).not.toMatch(/javascript:|vbscript:|data:text/)
    expect(screen.getByText('rel')).toBeInTheDocument() // shown as text, not a link
  })

  it('reference-style and HTML images never load (I1)', () => {
    const { container } = render(
      <AnswerMarkdown
        text={'![a][pic] <img src="x" onerror="alert(1)"> <svg onload=alert(1)>\n\n[pic]: https://evil.example/t.png'}
        citations={[]}
        onOpen={() => undefined}
      />,
    )
    expect(container.querySelector('img, svg, script, iframe')).toBeNull()
    expect(container.innerHTML).not.toMatch(/onerror|onload/)
  })

  it('renders lists and bold from Markdown', () => {
    const { container } = render(
      <AnswerMarkdown text={'**Dates:**\n\n- 5 Jan [S1]\n- 9 Jan [S1]'} citations={[CITE]} onOpen={() => undefined} />,
    )
    expect(container.querySelector('strong')).toHaveTextContent('Dates:')
    expect(container.querySelectorAll('li')).toHaveLength(2)
  })
})

describe('9G polish', () => {
  it('an answer citing only [S2] shows "Source 1"', () => {
    const second = { ...CITE, n: 2, marker: 'S2', shown: 1 }
    render(<AnswerMarkdown text="Exams start on 5 January [S2]." citations={[second]} onOpen={() => undefined} />)
    expect(screen.getByRole('button', { name: /^Source 1 from Exam rules/ })).toBeInTheDocument()
    expect(screen.queryByText(/Source 2/)).toBeNull()
  })

  it('no gap between a chip and the full stop after it', () => {
    const { container } = render(
      <AnswerMarkdown text="Exams start on 5 January [S1]." citations={[CITE]} onOpen={() => undefined} />,
    )
    const chip = container.querySelector('[data-inline-chip]')!
    expect(chip.nextSibling?.textContent).toBe('.')
    expect(chip.className).not.toMatch(/\bmx-|\bmr-/) // a right margin showed as "2026 ."
  })

  it('a title that starts with its own date is shown without it', async () => {
    const { displayTitle } = await import('./ask')
    expect(displayTitle('2026-08-24 Student Attendance Policy')).toBe('Student Attendance Policy')
    expect(displayTitle('Circular 18, 20 Nov 2026')).toBe('Circular 18, 20 Nov 2026')
    expect(displayTitle('2026-08-24')).toBe('2026-08-24') // nothing else: keep it
    const dated = { ...CITE, title: '2026-08-24 Student Attendance Policy' }
    render(<AnswerMarkdown text="At least 75% [S1]." citations={[dated]} onOpen={() => undefined} />)
    expect(screen.getByRole('button', { name: /^Source 1 from Student Attendance Policy,/ })).toBeInTheDocument()
  })
})

describe('9G polish: the Sources list', () => {
  it('lists the shown numbers in order, with titles without their leading date', async () => {
    const { Sources } = await import('./AnswerCard')
    const cites = [
      { ...CITE, n: 3, marker: 'S3', shown: 2, title: 'Holiday list' },
      { ...CITE, n: 2, marker: 'S2', shown: 1, title: '2026-08-24 Student Attendance Policy' },
    ]
    render(<Sources citations={cites} onOpen={() => undefined} />)
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items[0]).toMatch(/^Source 1Student Attendance Policy/)
    expect(items[1]).toMatch(/^Source 2Holiday list/)
  })
})
