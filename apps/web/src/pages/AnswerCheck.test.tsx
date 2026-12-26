// D80: staff see every step behind an answer; members never reach the page.
import { screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const RESULT = {
  question: 'How long are the exams?',
  question_used: 'How long are the exams?',
  queries: ['How long are the exams?'],
  corrections: {},
  parts: [],
  named_documents: ['Circular 34'],
  academic_years: [2026],
  weak: false,
  best_similarity: 0.7123,
  rerank: false,
  hits: [
    {
      rank: 1, source: 1, chunk_id: 'c-1', document_id: 'd-1', title: 'Circular 34 - Exam dates', doc_date: '2026-12-09',
      page: 2, section: null, similarity: 0.7123, vector_rank: 1, keyword_rank: null, score: 0.0164, content: 'Exams: 4 to 19 January',
    },
  ],
  notes: ['[S1] 04.01.2027 to 19.01.2027 = 16 calendar days'],
  context: '[S1] Circular 34',
  prompt: [{ role: 'system', content: 'You are AskDesk' }],
  raw_answer: 'They take 99 days [S1].',
  dropped: [{ text: 'They take 99 days [S1].', reason: 'not_in_source', numbers: [99], kept_part: null }],
  answer_type: 'not_found',
  answer: 'I couldn’t check my answer.',
  citations: [],
  not_found_reason: 'check_removed',
  not_found_explained: 'No sentence passed the check.',
  provider: 'groq',
  model: 'gpt-oss',
  prompt_version: 'answer-v7',
  latency_ms: 1200,
  status: 'NOT_VERIFIED',
  trace_id: 'abc123',
}

async function askIt(question = 'How long are the exams?') {
  await userEvent.type(await screen.findByLabelText('Question'), question)
  await userEvent.click(screen.getByRole('button', { name: 'Check' }))
}

describe('check an answer', () => {
  it('shows the search, the parts, the raw answer and why it was not found', async () => {
    const { calls } = mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'POST /debug/ask': json(RESULT) })
    renderAt('/answer-check')
    await askIt()
    expect(await screen.findByText(/No sentence passed the check\. \(check_removed\)/)).toBeInTheDocument()
    const found = screen.getByRole('region', { name: 'Parts found (1)' })
    expect(within(found).getByText('Given to the AI as S1')).toBeInTheDocument()
    expect(within(found).getByText(/Similarity 0\.712, meaning rank 1, word rank –/)).toBeInTheDocument()
    expect(screen.getByText(/^Found, but not verified, gpt-oss/)).toBeInTheDocument()
    expect(screen.getByText(/abc123/)).toBeInTheDocument()
    expect(screen.getByText('Not in the named source')).toBeInTheDocument()
    expect(screen.getByText('Numbers without a source: 99')).toBeInTheDocument()
    const sent = calls.find((c) => c.url.endsWith('/debug/ask'))!
    expect(await sent.json()).toEqual({ question: 'How long are the exams?', as_student: true })
  })

  it('shows every reply of the AI', async () => {
    const attempt = { provider: 'groq', model: 'gpt-oss', sources: [], context: '[S1] Plant Calendar' }
    const attempts = [
      { ...attempt, raw_answer: 'Lockers: 27 October to 5 November', removed: [{ text: 'Lockers: 27 October to 5 November', reason: 'no_citation' }] },
      { ...attempt, raw_answer: 'NOT_FOUND', removed: [] },
    ]
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'POST /debug/ask': json({ ...RESULT, attempts }) })
    renderAt('/answer-check')
    await askIt()
    const wrote = await screen.findByRole('region', { name: 'What the AI wrote' })
    expect(within(wrote).getByText('Reply 1 of 2, gpt-oss')).toBeInTheDocument()
    expect(within(wrote).getByText('No source named')).toBeInTheDocument()
    expect(within(wrote).getByText('NOT_FOUND')).toBeInTheDocument()
  })

  it('shows how the question ended and the skipped models', async () => {
    const providers_skipped = [{ provider: 'groq', model: 'big', reason: 'daily_limit' }]
    mockApi({ 'GET /me': json(makeMe({ role: 'staff' })), 'POST /debug/ask': json({ ...RESULT, providers_skipped, final_route: 'outage' }) })
    renderAt('/answer-check')
    await askIt()
    expect(await screen.findByText(/the AI could not be reached/)).toBeInTheDocument()
    expect(screen.getByText('Did not answer: groq big (daily_limit)')).toBeInTheDocument()
  })

  it('says when the check is switched off', async () => {
    mockApi({
      'GET /me': json(makeMe({ role: 'staff' })),
      'POST /debug/ask': json({ error: { code: 'not_found', message: 'Not found.' } }, 404),
    })
    renderAt('/answer-check')
    await askIt()
    expect(await screen.findByText('This check is switched off on this server.')).toBeInTheDocument()
  })

  it('is not for members', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    renderAt('/answer-check')
    await vi.waitFor(() => expect(window.location.pathname).not.toBe('/answer-check'))
    expect(screen.queryByLabelText('Question')).not.toBeInTheDocument()
  })
})
