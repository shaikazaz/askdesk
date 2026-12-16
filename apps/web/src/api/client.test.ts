import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError, api, errorMessage, toApiError, unwrap } from './client'
import { resetHttpStateForTests } from './http'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
  document.cookie = 'csrf_token=; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT'
})

describe('typed client', () => {
  it('sends typed requests through apiFetch (CSRF header, /api prefix)', async () => {
    document.cookie = 'csrf_token=tok; path=/'
    const fetchMock = vi.fn(async (_input: RequestInfo | URL) =>
      Response.json({ id: 'u1', email: 'a@b.c', role: 'admin', is_active: true }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const data = await unwrap(
      api.PATCH('/admin/users/{user_id}', {
        params: { path: { user_id: 'u1' } },
        body: { role: 'admin' },
      }),
    )
    expect(data.role).toBe('admin')
    const sent = fetchMock.mock.calls[0][0] as Request
    expect(new URL(sent.url).pathname).toBe('/api/admin/users/u1')
    expect(sent.headers.get('X-CSRF-Token')).toBe('tok')
    expect(await sent.json()).toEqual({ role: 'admin' })
  })

  it('turns the API error format into an ApiError with the server message', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        Response.json(
          { error: { code: 'last_admin', message: 'A workspace needs at least one admin.' } },
          { status: 409 },
        ),
      ),
    )
    const call = unwrap(
      api.PATCH('/admin/users/{user_id}', { params: { path: { user_id: 'u1' } }, body: { role: 'member' } }),
    )
    await expect(call).rejects.toMatchObject({
      status: 409,
      code: 'last_admin',
      message: 'A workspace needs at least one admin.',
    })
  })

  it('a network failure becomes a friendly offline error', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch')
      }),
    )
    await expect(unwrap(api.GET('/health'))).rejects.toMatchObject({ code: 'network' })
  })

  it('unknown error bodies get a generic message', () => {
    const error = toApiError(500, '<html>oops</html>')
    expect(error).toBeInstanceOf(ApiError)
    expect(error.message).toBe('Something went wrong. Please try again.')
    expect(errorMessage(new Error('internal detail'))).toBe('Something went wrong. Please try again.')
  })
})
