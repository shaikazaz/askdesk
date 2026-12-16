import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { resetHttpStateForTests } from '../api/http'
import { json, makeMe, mockApi, renderAt } from '../test/render'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

const STAFF = makeMe({ role: 'staff' })
const OD = { id: 't1', term: 'OD', expansion: 'on-duty', updated_at: '2026-12-16T10:00:00Z' }

describe('glossary page (SPEC D8)', () => {
  it('lists terms and adds one, then empties the form', async () => {
    let body: unknown = null
    let list = [OD]
    mockApi({
      'GET /me': json(STAFF),
      'GET /glossary': async () => Response.json(list),
      'POST /glossary': async (req) => {
        body = await req.json()
        const added = { id: 't2', term: 'CGPA', expansion: 'grade average', updated_at: '2026-12-16T11:00:00Z' }
        list = [added, OD]
        return Response.json(added, { status: 201 })
      },
    })
    renderAt('/glossary')
    expect(await screen.findByText('on-duty')).toBeInTheDocument()
    const add = screen.getByRole('button', { name: 'Add' })
    expect(add).toBeDisabled() // term and meaning are both needed
    const form = screen.getByRole('region', { name: 'Add a term' })
    await userEvent.type(within(form).getByLabelText('Term'), ' CGPA ')
    await userEvent.type(within(form).getByLabelText('Meaning'), 'grade average')
    await userEvent.click(add)
    await waitFor(() => expect(body).toEqual({ term: 'CGPA', expansion: 'grade average' }))
    expect(await screen.findByText('grade average')).toBeInTheDocument()
    expect(within(form).getByLabelText('Term')).toHaveValue('')
  })

  it('edits a term and shows a duplicate error', async () => {
    const sent: unknown[] = []
    mockApi({
      'GET /me': json(STAFF),
      'GET /glossary': json([OD]),
      'PATCH /glossary/t1': async (req) => {
        sent.push(await req.json())
        return Response.json(
          { error: { code: 'duplicate_term', message: 'This term is already in the glossary.' } },
          { status: 409 },
        )
      },
    })
    renderAt('/glossary')
    await userEvent.click(await screen.findByRole('button', { name: 'Edit OD' }))
    const meaning = screen.getAllByLabelText('Meaning')[1]
    await userEvent.clear(meaning)
    await userEvent.type(meaning, 'on duty leave')
    await userEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('This term is already in the glossary.')).toBeInTheDocument()
    expect(sent).toEqual([{ term: 'OD', expansion: 'on duty leave' }])
  })

  it('deletes a term only after confirming', async () => {
    let deleted = false
    mockApi({
      'GET /me': json(STAFF),
      'GET /glossary': async () => Response.json(deleted ? [] : [OD]),
      'DELETE /glossary/t1': async () => {
        deleted = true
        return new Response(null, { status: 204 })
      },
    })
    renderAt('/glossary')
    await userEvent.click(await screen.findByRole('button', { name: 'Delete OD' }))
    const dialog = screen.getByRole('dialog')
    expect(within(dialog).getByText(/no longer be searched with "on-duty"/)).toBeInTheDocument()
    await userEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    expect(await screen.findByText(/No terms yet/)).toBeInTheDocument()
  })

  it('members are sent to the chat', async () => {
    mockApi({ 'GET /me': json(makeMe({ role: 'member' })) })
    renderAt('/glossary')
    await waitFor(() => expect(window.location.pathname).toBe('/chat'))
  })
})
