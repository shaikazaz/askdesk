// 9C2 WE2 + WE6: one refresh at a time across tabs; logout in one tab clears the others.
import { describe, expect, it, vi, afterEach } from 'vitest'
import { refreshSession, resetHttpStateForTests } from '../api/http'

afterEach(() => {
  vi.unstubAllGlobals()
  resetHttpStateForTests()
})

describe('refresh across tabs', () => {
  it('runs inside a Web Lock when the browser has one', async () => {
    const names: string[] = []
    const request = vi.fn(async (name: string, run: () => Promise<Response>) => {
      names.push(name)
      return run()
    })
    vi.stubGlobal('navigator', { ...navigator, locks: { request } })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 200 })))
    expect(await refreshSession()).toBe(true)
    expect(names).toEqual(['askdesk-refresh'])
  })

  it('still refreshes in browsers without Web Locks', async () => {
    vi.stubGlobal('navigator', { ...navigator, locks: undefined })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 200 })))
    expect(await refreshSession()).toBe(true)
  })
})

describe('session changes reach other tabs', () => {
  it('announces logout/login on a BroadcastChannel', async () => {
    const got: unknown[] = []
    const other = new BroadcastChannel('askdesk-session')
    other.onmessage = (e) => got.push(e.data)
    const { announceSessionChange } = await import('./session')
    announceSessionChange()
    await vi.waitFor(() => expect(got).toEqual(['changed']))
    other.close()
  })
})
