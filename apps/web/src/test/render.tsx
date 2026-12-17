// Test helpers: render the whole app at a URL with a fake API.
import { render } from '@testing-library/react'
import { StrictMode } from 'react'
import { BrowserRouter } from 'react-router'
import { vi } from 'vitest'
import App, { makeQueryClient } from '../App'
import type { Me } from '../api/client'

export type Handler = (req: Request) => Response | Promise<Response>

// "METHOD /path" -> handler. Paths are API paths without the /api prefix.
export function mockApi(routes: Record<string, Handler>) {
  const calls: Request[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const req = input as Request
    calls.push(req.clone())
    const url = new URL(req.url)
    const path = url.pathname.replace(/^\/api/, '')
    const handler = routes[`${req.method} ${path}`]
    if (handler) return handler(req)
    if (path === '/me' || path === '/auth/refresh') {
      return Response.json({ error: { code: 'unauthorized', message: 'Please log in.' } }, { status: 401 })
    }
    return Response.json({ error: { code: 'not_found', message: `No mock for ${req.method} ${path}` } }, { status: 404 })
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls, fetchMock }
}

export function renderAt(path: string) {
  window.history.pushState({}, '', path)
  const client = makeQueryClient()
  client.setDefaultOptions({ queries: { retry: false, refetchOnWindowFocus: false }, mutations: { retry: false } })
  return render(
    <StrictMode>
      <BrowserRouter>
        <App client={client} />
      </BrowserRouter>
    </StrictMode>,
  )
}

export function makeMe(overrides: Partial<Me> = {}): Me {
  return {
    id: 'user-1',
    email: 'ravi@college.edu',
    role: 'member',
    is_guest: false,
    guest_expires_at: null,
    workspace: { slug: 'cse', name: 'CSE Department', is_demo: false, example_questions: [] },
    two_factor_enabled: false,
    two_factor_setup_required: false,
    ...overrides,
  }
}

export const json = (body: unknown, status = 200) => () => Response.json(body, { status })
