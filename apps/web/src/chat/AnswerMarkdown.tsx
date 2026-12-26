// Answer text as Markdown (SPEC K1, I1): no raw HTML and no images, ever. [S#] markers
// become tappable chips that open the source viewer. Markers without a known citation
// stay plain text.
import Markdown, { type Components } from 'react-markdown'
import { type Citation, displayTitle, shownNumber } from './ask'
import { formatDate, freshnessNote } from './SourceViewer'

const MARKER = /\[S(\d{1,2})\]/g
const CITE_PREFIX = '#cite-'

export function linkMarkers(text: string, known: Set<number>): string {
  return text.replace(MARKER, (whole, n: string) =>
    known.has(Number(n)) ? `[S${n}](${CITE_PREFIX}${n})` : whole,
  )
}

function safeHref(href: string | undefined): string | null {
  if (!href) return null
  try {
    const url = new URL(href)
    // SPEC I1: only web and email links; javascript:, data:, vbscript: ... become plain text.
    return ['https:', 'http:', 'mailto:'].includes(url.protocol) ? url.href : null
  } catch {
    return null
  }
}

export function AnswerMarkdown({
  text,
  citations,
  onOpen,
}: {
  text: string
  citations: Citation[]
  onOpen: (citation: Citation) => void
}) {
  const byNumber = new Map(citations.map((c) => [c.n, c]))
  const components: Components = {
    a: ({ href, children }) => {
      if (href?.startsWith(CITE_PREFIX)) {
        const citation = byNumber.get(Number(href.slice(CITE_PREFIX.length)))
        if (citation) {
          return (
            <button
              type="button"
              onClick={() => onOpen(citation)}
              title={freshnessNote(citation) ?? undefined}
              data-inline-chip
              // Small inside the sentence; the ::before layer makes the tap area 44 px+
              // without making the line taller. The Sources list below has full-size buttons.
              // 7.7: the chip shows the document date; an amber chip was changed later.
              // 9D: a small ruled slip, "Source 1" (ST11: no "S1" jargon)
              className={`relative ml-1 inline-flex font-sans items-center gap-1 rounded border px-2 align-baseline text-sm font-medium leading-5 transition-colors before:absolute before:-inset-x-2 before:-inset-y-3 before:content-[''] focus-visible:outline-2 focus-visible:outline-seal-700 ${freshnessNote(citation) ? 'border-warn-700 text-warn-800 hover:bg-warn-50' : 'border-seal-700 text-seal-800 hover:bg-seal-50'}`}
            >
              {/* 9D (WCAG 2.5.3): the name is built from the visible text plus screen-reader-only
                  words, so it starts with what is on screen: "Source 1 from Exam rules, 16 Jul 2025, page 3" */}
              {/* The hidden words start with a space: browsers put one before an sr-only
                  element anyway, so every browser and jsdom give the same name */}
              Source {shownNumber(citation)}{' '}
              <span className="sr-only">
                {`from ${displayTitle(citation.title)}${citation.doc_date ? `, ${formatDate(citation.doc_date)}` : ''}${citation.page ? `, page ${citation.page}` : ''}${freshnessNote(citation) ? `. ${freshnessNote(citation)}` : ''}`}
              </span>
              {citation.doc_date && (
                <span aria-hidden="true" className="font-normal text-ink-600">
                  {formatDate(citation.doc_date)}
                </span>
              )}
              {freshnessNote(citation) && <span aria-hidden="true">↻</span>}
            </button>
          )
        }
      }
      const safe = safeHref(href)
      if (!safe) return <span>{children}</span>
      return (
        <a href={safe} target="_blank" rel="noopener noreferrer nofollow" className="text-seal-800 underline">
          {children}
        </a>
      )
    },
  }
  return (
    <div className="answer-text flex max-w-[68ch] flex-col gap-3 font-serif text-base leading-relaxed text-ink-900 [&_:is(h1,h2,h3)]:text-base [&_:is(h1,h2,h3)]:font-semibold [&_li]:pl-1 [&_ol]:flex [&_ol]:list-decimal [&_ol]:flex-col [&_ol]:gap-1 [&_ol]:pl-6 [&_strong]:font-semibold [&_ul]:flex [&_ul]:list-disc [&_ul]:flex-col [&_ul]:gap-1 [&_ul]:pl-6 marker:[&_li]:text-ink-500">
      <Markdown
        skipHtml
        disallowedElements={['img', 'script', 'iframe', 'style']}
        unwrapDisallowed
        components={components}
      >
        {linkMarkers(text, new Set(byNumber.keys()))}
      </Markdown>
    </div>
  )
}
