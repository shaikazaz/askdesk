// Typed API client. Types come from the API's OpenAPI file:
//   npm run gen:api   (reads ../backend/openapi.json, writes src/api/schema.d.ts)
import createClient from 'openapi-fetch'
import { API_BASE, apiFetch } from './http'
import type { components, paths } from './schema'

export type Schemas = components['schemas']
export type Me = Schemas['MeOut']
export type DocumentOut = Schemas['DocumentOut']
export type ChunkOut = Schemas['ChunkOut']
export type UserOut = Schemas['UserOut']
export type SourceOut = Schemas['SourceOut']
export type Role = Me['role']
export type DocStatus = DocumentOut['status']

// Absolute base URL: the Request constructor needs one outside a browser page (tests).
export const api = createClient<paths>({
  baseUrl: `${globalThis.location?.origin ?? ''}${API_BASE}`,
  fetch: apiFetch,
})

// Our API's one error format: {"error": {"code", "message", "request_id"}}.
export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

const FALLBACK_MESSAGE = 'Something went wrong. Please try again.'
const OFFLINE_MESSAGE = 'Cannot reach AskDesk. Check your connection and try again.'

export function toApiError(status: number, body: unknown): ApiError {
  const error = (body as { error?: { code?: unknown; message?: unknown } } | null)?.error
  const code = typeof error?.code === 'string' ? error.code : 'error'
  const message = typeof error?.message === 'string' ? error.message : FALLBACK_MESSAGE
  return new ApiError(status, code, message)
}

// Turn an openapi-fetch result into data, or throw an ApiError (for TanStack Query).
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result
  try {
    result = await call
  } catch {
    throw new ApiError(0, 'network', OFFLINE_MESSAGE)
  }
  if (result.error !== undefined || !result.response.ok) {
    throw toApiError(result.response.status, result.error)
  }
  return result.data as T
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message
  return FALLBACK_MESSAGE
}
