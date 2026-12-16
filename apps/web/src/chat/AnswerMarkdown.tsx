// Answer text as Markdown (SPEC K1, I1): no raw HTML and no images, ever. [S#] markers
// become tappable chips that open the source viewer. Markers without a known citation
// stay plain text.
import Markdown, { type Components } from 'react-markdown'
import type { Citation } from './ask'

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
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : null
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
              aria-label={`Source ${citation.n}: ${citation.title}${citation.page ? `, page ${citation.page}` : ''}`}
              data-inline-chip
              // Small inside the sentence; the ::before layer makes the tap area 44 px+
              // without making the line taller. The Sources list below has full-size buttons.
              className="relative mx-0.5 inline-flex items-center rounded-full border border-blue-300 bg-blue-50 px-2 align-baseline text-xs font-semibold leading-5 text-blue-900 before:absolute before:-inset-x-2 before:-inset-y-3 before:content-[''] hover:bg-blue-100 focus-visible:outline-2 focus-visible:outline-blue-700"
            >
              S{citation.n}
            </button>
          )
        }
      }
      const safe = safeHref(href)
      if (!safe) return <span>{children}</span>
      return (
        <a href={safe} target="_blank" rel="noopener noreferrer nofollow" className="text-blue-800 underline">
          {children}
        </a>
      )
    },
  }
  return (
    <div className="answer-text flex flex-col gap-2 leading-relaxed [&_ol]:list-decimal [&_ol]:pl-6 [&_ul]:list-disc [&_ul]:pl-6">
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
