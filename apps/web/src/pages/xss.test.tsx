// SPEC I1: text written by people (document titles, glossary terms, escalations, staff
// answers) is shown as text: no element from it reaches the page, no handler runs.
import { screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const EVIL = '<img src=x onerror="window.__xss=1"><script>window.__xss=2</script>[a](javascript:alert(1))![t](https://evil.example/t.png)'

function expectInert(container: HTMLElement) {
  expect(container.querySelector('img, script, iframe, svg[onload]')).toBeNull()
  expect(container.querySelector('a[href^="javascript"]')).toBeNull()
  expect((window as unknown as { __xss?: number }).__xss).toBeUndefined()
}

describe('people-written text is rendered as text (XSS)', () => {
  it('glossary term and meaning', async () => {
    mockApi({
      'GET /me': json(makeMe({ role: 'staff', two_factor_enabled: true })),
      'GET /glossary': json([{ id: 't1', term: '<b>OD</b>', expansion: EVIL, updated_at: '2026-12-16T10:00:00Z' }]),
    })
    const { container } = renderAt('/glossary')
    expect(await screen.findByText(EVIL)).toBeInTheDocument() // the literal characters
    expect(screen.getByText('<b>OD</b>')).toBeInTheDocument()
    expectInert(container)
  })

  it('escalation question and staff answer', async () => {
    mockApi({
      'GET /me': json(makeMe()),
      'GET /me/escalations': json([
        {
          id: 'e1',
          question: EVIL,
          note: EVIL,
          status: 'answered',
          answer: `Staff: ${EVIL}`,
          created_at: '2026-12-15T09:00:00Z',
          answered_at: '2026-12-15T11:00:00Z',
        },
      ]),
    })
    const { container } = renderAt('/my-escalations')
    expect(await screen.findByText(`Staff: ${EVIL}`)).toBeInTheDocument()
    expectInert(container)
  })

  it('document title in the staff list', async () => {
    mockApi({
      'GET /me': json(makeMe({ role: 'staff', two_factor_enabled: true })),
      'GET /documents': json([
        {
          id: 'd1',
          version_group_id: 'g1',
          version: 1,
          title: EVIL,
          original_filename: '<svg onload=alert(1)>.pdf',
          mime_type: 'application/pdf',
          size_bytes: 1000,
          page_count: 2,
          status: 'published',
          visibility: 'everyone',
          doc_date: '2026-07-02',
          failure_reason: null,
          personal_data: null,
          personal_data_confirmed_at: null,
          created_at: '2026-07-02T00:00:00Z',
          published_at: '2026-07-02T00:00:00Z',
        },
      ]),
    })
    const { container } = renderAt('/documents')
    expect(await screen.findByText(EVIL)).toBeInTheDocument()
    expectInert(container)
  })
})
