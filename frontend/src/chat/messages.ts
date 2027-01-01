// The chat's messages, and how they are kept in this browser tab.
//
// Every question gets an id here, before it is sent. The server saves the question under the
// same id, so "Try again" (also after a lost connection) never stores the question twice.
import type { Schemas } from '../api/client'
import { chatStorageKey } from '../auth/session'
import type { AnswerType, Citation, Suggestion, VerifiedSource } from './ask'

export type UserMessage = { id: string; role: 'user'; text: string }
export type AssistantMessage = {
  id: string
  role: 'assistant'
  asked: string // the question this answers
  questionId?: string // the id of that question on the server
  messageId?: string // the server's id of this answer, for feedback
  text: string
  streaming: boolean
  citations: Citation[]
  answerType?: AnswerType | 'stopped'
  errorCode?: string
  retryAt?: string // when the AI service says it has room again
  verifiedQuestion?: string | null
  verifiedOn?: string | null
  verifiedSources?: VerifiedSource[]
  notMine?: boolean // "Search the documents instead" was pressed
  verifiedOnly?: boolean
  suggestions?: Suggestion[] // SPEC D12: closest documents
  standalone?: string | null // 9C C5: the follow-up as AskDesk understood it
  backup?: boolean // 9C C7: the backup AI answered
  removed?: number // 9D ST2: sentences the source check removed
  stable?: string // the streamed text before the newest chunk
  answeredAt?: string // 9D ST8
  partial?: boolean // D83: a part of the question has no answer
  withheld?: boolean // D84: an old answer whose source may not be read any more
}
export type Message = UserMessage | AssistantMessage
export type SavedChat = { conversationId: string | null; messages: Message[] }

export const UNFINISHED = 'This answer was not finished. Your question is saved.'
const MAX_SAVED = 40

// crypto.randomUUID only exists on https and localhost; a phone on the same Wi-Fi uses http.
export function newId(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 0x0f) | 0x40
  bytes[8] = (bytes[8] & 0x3f) | 0x80
  const hex = [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

const unfinished = (asked: string, questionId?: string): AssistantMessage => ({
  id: newId(),
  role: 'assistant',
  asked,
  questionId,
  text: UNFINISHED,
  streaming: false,
  citations: [],
  answerType: 'error',
})

// Kept per tab and user (gone when the tab closes), and cleared on logout. The question is
// saved at once; an answer that is still being written is saved as "not finished".
export function saveChat(userId: string, chat: SavedChat): void {
  const messages = chat.messages
    .slice(-MAX_SAVED)
    .map((m) => (m.role === 'assistant' && m.streaming ? { ...unfinished(m.asked, m.questionId), id: m.id } : m))
  try {
    sessionStorage.setItem(chatStorageKey(userId), JSON.stringify({ ...chat, messages }))
  } catch {
    // storage full or blocked: the chat still works, it just won't survive a reload
  }
}

export function loadChat(userId: string | undefined): SavedChat {
  const empty = { conversationId: null, messages: [] }
  if (!userId) return empty
  try {
    const saved = JSON.parse(sessionStorage.getItem(chatStorageKey(userId)) ?? 'null') as SavedChat | null
    return saved && Array.isArray(saved.messages)
      ? { conversationId: saved.conversationId ?? null, messages: saved.messages }
      : empty
  } catch {
    return empty // a damaged entry: start fresh
  }
}

// A past chat from the server, as the chat page shows it. A question without any answer
// (the server stopped in the middle) gets a "not finished" note with "Try again".
export function fromServer(detail: Schemas['ConversationDetail']): SavedChat {
  const messages: Message[] = []
  let question: { id: string; text: string } | null = null
  let answered = true
  const close = () => {
    if (question && !answered) messages.push(unfinished(question.text, question.id))
  }
  for (const m of detail.messages) {
    if (m.role === 'user') {
      close()
      question = { id: m.id, text: m.content }
      answered = false
      messages.push({ id: m.id, role: 'user', text: m.content })
    } else {
      answered = true
      messages.push({
        id: m.id,
        role: 'assistant',
        asked: question?.text ?? '',
        questionId: question?.id,
        messageId: m.id,
        text: m.content,
        streaming: false,
        citations: m.citations as unknown as Citation[],
        answerType: (m.answer_type ?? 'answer') as AnswerType,
        answeredAt: m.created_at,
        withheld: m.withheld,
      })
    }
  }
  close()
  return { conversationId: detail.id, messages }
}
