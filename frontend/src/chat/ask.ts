// POST /ask as a typed stream of events (SPEC E4: meta, token, citation, done, error).
import { ApiError, type Schemas, api, toApiError } from '../api/client'
import { readSse } from './sse'

// What the server sends for one [S#] (no chunk text: the source viewer loads it).
export type Citation = {
  n: number
  marker: string
  chunk_id: string | null // null for the document catalog (SPEC D13)
  document_id: string | null
  title: string
  doc_date: string | null
  page: number | null
  section: string | null
  is_ocr: boolean
  kind?: 'chunk' | 'catalog'
  content?: string // the catalog's own text (it has no chunk to load)
  // 7.7 "Can I trust this source?": a newer cited document changed it, or a newer version exists
  changed_by?: DocRef
  newer_version?: DocRef
  academic_year?: string | null // 9C2 ST7: "AY 2025-26", from the document date
  applies_to?: string | null // 9E E1: "For ECE, 2nd year"; null = everyone
  moved?: boolean // D84: the document was read again since; open its page instead
  shown?: number // 9G: the number the student sees (1, 2, ... in citation order); n stays [S#]
}

// 9G: "Source 1, 2, ..." in the order the answer cites them (older saved chats: n)
export const shownNumber = (c: Pick<Citation, 'n' | 'shown'>): number => c.shown ?? c.n

// 9G: a title that starts with its own date ("2026-08-24 Student Attendance Policy") repeats
// the date shown beside it; students see it without. Stored titles don't change.
export const displayTitle = (title: string): string => title.replace(/^\d{4}-\d{2}-\d{2}[\s_:-]+(?=\S)/, '')

export type DocRef = { title: string; doc_date: string | null; document_id?: string }

export type VerifiedSource = { document_id: string; title: string; doc_date: string | null }

// personal / refused (9E E2): a fixed reply about the asker's own records / someone else's
export type AnswerType = 'answer' | 'not_found' | 'verified' | 'error' | 'clarify' | 'personal' | 'refused'

// SPEC D12: the closest documents when nothing was found (opens the source viewer)
export type Suggestion = {
  document_id: string
  chunk_id: string
  title: string
  doc_date: string | null
  page: number | null
}

export type MetaData = {
  conversation_id: string
  user_message_id: string
  standalone_question: string
  prompt_version: string
  mode: 'normal' | 'verified_only'
  remaining_today?: number | null // 9C2 ST10
  daily_limit?: number | null
}

export type DoneData = {
  message_id: string
  conversation_id: string
  answer_type: AnswerType
  content: string
  citations: Citation[]
  // A staff-approved answer served before search (SPEC F3)
  verified?: { id: string; question: string | null; sources?: VerifiedSource[]; verified_on?: string | null }
  suggestions?: Suggestion[]
  // 9C C7: a fallback AI wrote this answer (the first provider was unavailable)
  backup_provider?: boolean
  partial?: boolean // D83: a part of the question has no answer
  // sentences the source check removed (9C2 ST2), shown by the chat (9D)
  checks?: { dropped_uncited?: number; dropped_ungrounded?: number; moved_citations?: number }
}

// retry_after: seconds, only when the AI service itself said when it has room again
export type ErrorData = Partial<DoneData> & { code: string; message: string; retry_after?: number }

export type AskEvent =
  | { type: 'meta'; data: MetaData }
  | { type: 'token'; data: { text: string } }
  | { type: 'citation'; data: Citation }
  | { type: 'done'; data: DoneData }
  | { type: 'error'; data: ErrorData }

// 9C2 ST10: say when to ask again instead of a vague "too many requests".
export function tooMany(response: Response, fallback: ApiError): ApiError {
  const seconds = Number(response.headers.get('Retry-After'))
  if (fallback.code === 'rate_limited' && seconds > 0 && seconds <= 300) {
    return new ApiError(429, 'rate_limited', `Too many questions at once. Ask again in ${seconds} s.`)
  }
  return fallback // the daily limit: the server's own message ("come back tomorrow")
}

const KNOWN = new Set(['meta', 'token', 'citation', 'done', 'error'])

export async function* askStream(body: Schemas['AskIn'], signal?: AbortSignal): AsyncGenerator<AskEvent> {
  let result
  try {
    result = await api.POST('/ask', { body, parseAs: 'stream', signal })
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError(0, 'network', 'Cannot reach AskDesk. Check your connection and try again.')
  }
  const { data, error, response } = result
  if (response.status === 429) throw tooMany(response, toApiError(429, error))
  if (!response.ok || !data) throw toApiError(response.status, error)
  for await (const event of readSse(data as ReadableStream<Uint8Array>)) {
    if (!KNOWN.has(event.event)) continue
    try {
      yield { type: event.event, data: JSON.parse(event.data) } as AskEvent
    } catch {
      // A broken event is skipped; the stream still ends with done or error.
    }
  }
}
