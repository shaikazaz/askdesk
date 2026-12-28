// SPEC I2: the web app's security headers (vite preview now, Caddy in production).
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import {
  BASE_SECURITY_HEADERS,
  CSP_POLICY,
  cspHeaderName,
  parseCspMode,
  webSecurityHeaders,
} from './security-headers.ts'

describe('web CSP', () => {
  it('has the agreed directives and no unsafe sources', () => {
    expect(CSP_POLICY).toBe(
      "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; " +
        "connect-src 'self'; font-src 'self'; manifest-src 'self'; worker-src 'self'; " +
        "object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; " +
        'report-uri /api/csp-report',
    )
    expect(CSP_POLICY).not.toContain('unsafe')
    expect(CSP_POLICY).not.toContain('*')
  })

  it('CSP_MODE picks the header name; default is report-only', () => {
    expect(parseCspMode(undefined)).toBe('report-only')
    expect(parseCspMode('')).toBe('report-only')
    expect(parseCspMode('enforce')).toBe('enforce')
    expect(cspHeaderName('enforce')).toBe('Content-Security-Policy')
    expect(cspHeaderName('report-only')).toBe('Content-Security-Policy-Report-Only')
  })

  it('refuses an unknown CSP_MODE instead of silently dropping the CSP', () => {
    expect(() => parseCspMode('off')).toThrow(/CSP_MODE/)
    expect(() => parseCspMode('ENFORCE')).toThrow(/CSP_MODE/)
  })

  it('sends the base headers in both modes, and only one CSP header', () => {
    for (const mode of ['report-only', 'enforce'] as const) {
      const headers = webSecurityHeaders(mode)
      expect(headers).toMatchObject(BASE_SECURITY_HEADERS)
      const csp = Object.keys(headers).filter((h) => h.startsWith('Content-Security-Policy'))
      expect(csp).toEqual([cspHeaderName(mode)])
    }
    expect(BASE_SECURITY_HEADERS['X-Content-Type-Options']).toBe('nosniff')
    expect(BASE_SECURITY_HEADERS['X-Frame-Options']).toBe('DENY')
  })
})

// The Caddy snippet lives at the repo root (docs/deploy); the web container mounts only
// frontend, so this part runs in CI.
const SNIPPET = join(import.meta.dirname, '..', 'infrastructure', 'deployment', 'caddy', 'caddy-headers.snippet')

describe.skipIf(!existsSync(SNIPPET))('Caddy snippet (production, Prompt 10)', () => {
  const text = existsSync(SNIPPET) ? readFileSync(SNIPPET, 'utf-8') : ''

  it('has the same CSP for both modes, only on non-API paths', () => {
    expect(text).toContain(`Content-Security-Policy-Report-Only "${CSP_POLICY}"`)
    expect(text).toContain(`header @askdesk_web Content-Security-Policy "${CSP_POLICY}"`)
    expect(text).toContain('@askdesk_web not path /api/*')
  })

  it('has the same base headers plus HSTS', () => {
    for (const [name, value] of Object.entries(BASE_SECURITY_HEADERS)) {
      expect(text).toContain(`${name} "${value}"`)
    }
    expect(text).toContain('Strict-Transport-Security "max-age=31536000; includeSubDomains"')
  })
})
