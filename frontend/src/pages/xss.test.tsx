// SPEC I1: text written by people (document titles) is shown as text: no element from it reaches the page, no handler runs.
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
