// One chat: ask a question, read the answer as it streams in, stop it, try again.
// The text streamed as tokens is only a preview. When `done` arrives its `content` replaces
// it, because the server's source check may remove sentences after they were streamed.
import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { ApiError } from '../api/client'
import { type AskEvent, askStream } from './ask'
import { type AssistantMessage, type Message, loadChat, newId, saveChat } from './messages'

const BROKEN = 'The answer stopped halfway. Please ask again.'

type AskOptions = {
  skipVerified?: boolean // search the documents, don't use a verified answer
  retry?: AssistantMessage // answer this one's question again, in its place
}

export function useChat(userId: string | undefined, previewDrafts: boolean) {
  const [restored] = useState(() => loadChat(userId))
  const [messages, setMessages] = useState<Message[]>(restored.messages)
  const [conversationId, setConversationId] = useState<string | null>(restored.conversationId)
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('') // read out by screen readers
  const [left, setLeft] = useState<{ left: number; limit: number } | null>(null)
  const running = useRef<{ controller: AbortController; answerId: string } | null>(null)
  const queryClient = useQueryClient()

  // Leaving the page ends the request; the server then stops asking the AI.
  useEffect(() => () => running.current?.controller.abort(), [])

  // Save when a question is asked and when an answer ends, not at every streamed word.
  const streaming = messages.some((m) => m.role === 'assistant' && m.streaming)
  const savedKey = useRef('')
  useEffect(() => {
    const key = streaming ? `${messages.length} ${conversationId}` : ''
    if (!userId || (streaming && key === savedKey.current)) return
    savedKey.current = key
    saveChat(userId, { conversationId, messages })
  }, [userId, messages, conversationId, streaming])

  const change = (id: string, to: Partial<AssistantMessage> | ((m: AssistantMessage) => Partial<AssistantMessage>)) =>
    setMessages((all) =>
      all.map((m) => (m.id === id && m.role === 'assistant' ? { ...m, ...(typeof to === 'function' ? to(m) : to) } : m)),
    )

  function show(answerId: string, asked: string, event: AskEvent) {
    if (event.type === 'meta') {
      const { conversation_id, remaining_today, daily_limit, standalone_question, mode } = event.data
      setConversationId(conversation_id)
      if (remaining_today != null && daily_limit != null) setLeft({ left: remaining_today, limit: daily_limit })
      const rewritten = standalone_question && standalone_question.trim().toLowerCase() !== asked.toLowerCase()
      change(answerId, { verifiedOnly: mode === 'verified_only', standalone: rewritten ? standalone_question : null })
    } else if (event.type === 'token') {
      change(answerId, (m) => ({ stable: m.text, text: m.text + event.data.text }))
    } else if (event.type === 'citation') {
      change(answerId, (m) =>
        m.citations.some((c) => c.n === event.data.n) ? {} : { citations: [...m.citations, event.data] },
      )
    } else if (event.type === 'done') {
      const done = event.data
      change(answerId, {
        text: done.content,
        messageId: done.message_id,
        citations: done.citations,
        answerType: done.answer_type,
        verifiedQuestion: done.verified?.question ?? null,
        verifiedOn: done.verified?.verified_on ?? null,
        verifiedSources: done.verified?.sources ?? [],
        suggestions: done.suggestions ?? [],
        partial: done.partial === true,
        backup: done.backup_provider === true,
        removed: (done.checks?.dropped_uncited ?? 0) + (done.checks?.dropped_ungrounded ?? 0),
        answeredAt: new Date().toISOString(),
        streaming: false,
      })
    } else {
      const { message, message_id, citations, code, retry_after } = event.data
      change(answerId, {
        text: message,
        messageId: message_id,
        citations: citations ?? [],
        answerType: 'error',
        errorCode: code,
        retryAt: retry_after ? new Date(Date.now() + retry_after * 1000).toISOString() : undefined,
        streaming: false,
      })
    }
  }

  async function ask(text: string, { skipVerified = false, retry }: AskOptions = {}) {
    const question = text.trim()
    if (!question || busy) return
    const again = !!retry
    const questionId = retry?.questionId ?? newId()
    const answerId = newId()
    const waiting: AssistantMessage = {
      id: answerId,
      role: 'assistant',
      asked: question,
      questionId,
      text: '',
      streaming: true,
      citations: [],
    }
    setMessages((all) => {
      if (!again) return [...all, { id: questionId, role: 'user', text: question }, waiting]
      // a verified answer stays above the new one; a failed or hidden answer is replaced
      return skipVerified ? [...all, waiting] : all.map((m) => (m.id === retry.id ? waiting : m))
    })
    setBusy(true)
    setStatus('Answering…')
    const controller = new AbortController()
    running.current = { controller, answerId }
    const failed = (message: string) =>
      change(answerId, { text: message, answerType: 'error', citations: [], streaming: false })
    let finished = false
    try {
      const body = {
        question,
        question_id: questionId,
        conversation_id: conversationId,
        preview_drafts: previewDrafts,
        skip_verified: skipVerified,
      }
      for await (const event of askStream(body, controller.signal)) {
        if (controller.signal.aborted) return
        show(answerId, question, event)
        finished ||= event.type === 'done' || event.type === 'error'
      }
      if (controller.signal.aborted) return
      if (!finished) failed(BROKEN)
      setStatus('Answer ready.')
    } catch (error) {
      if (controller.signal.aborted) return
      failed(error instanceof ApiError ? error.message : BROKEN)
      setStatus('')
    } finally {
      if (running.current?.controller === controller) {
        running.current = null
        setBusy(false)
      }
      void queryClient.invalidateQueries({ queryKey: ['conversations'] })
    }
  }

  // Closing the request is the stop signal: the server notices it, ends its request to the AI
  // service and saves the question with a "stopped" note.
  function stop() {
    const now = running.current
    if (!now) return
    now.controller.abort()
    running.current = null
    change(now.answerId, { text: '', citations: [], answerType: 'stopped', streaming: false })
    setBusy(false)
    setStatus('Stopped.')
  }

  function open(chat: { conversationId: string | null; messages: Message[] }) {
    setMessages(chat.messages)
    setConversationId(chat.conversationId)
    setStatus('')
  }

  const markNotMine = (id: string) => change(id, { notMine: true })
  return { messages, busy, status, left, ask, stop, open, markNotMine }
}
