// SPEC I2: security headers for the web app (the built pages, not the API).
// `vite preview` (the e2e server) sends them from here; Caddy sends the same in production
// (infrastructure/deployment/caddy/caddy-headers.snippet, checked against this file by security-headers.test.ts).
// The dev server (`vite`) does NOT send the CSP: React's hot reload needs inline scripts.

export type CspMode = 'report-only' | 'enforce'

// No 'unsafe-inline' anywhere: the app has no inline scripts or style attributes. Images
// may be data: URIs (the 2FA QR code is an SVG drawn by our own server).
export const CSP_DIRECTIVES: ReadonlyArray<readonly [string, string]> = [
  ['default-src', "'self'"],
  ['script-src', "'self'"],
  ['style-src', "'self'"],
  ['img-src', "'self' data:"],
  ['connect-src', "'self'"],
  ['font-src', "'self'"],
  ['manifest-src', "'self'"],
  ['worker-src', "'self'"],
  ['object-src', "'none'"],
  ['base-uri', "'self'"],
  ['form-action', "'self'"],
  ['frame-ancestors', "'none'"],
  ['report-uri', '/api/csp-report'],
]

export const CSP_POLICY = CSP_DIRECTIVES.map(([name, value]) => `${name} ${value}`).join('; ')

export const BASE_SECURITY_HEADERS: Readonly<Record<string, string>> = {
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
  'Cross-Origin-Opener-Policy': 'same-origin',
  'X-Frame-Options': 'DENY',
}

export function parseCspMode(value: string | undefined): CspMode {
  if (value === undefined || value === '') return 'report-only'
  if (value === 'report-only' || value === 'enforce') return value
  throw new Error(`CSP_MODE must be "report-only" or "enforce", got "${value}"`)
}

export function cspHeaderName(mode: CspMode): string {
  return mode === 'enforce' ? 'Content-Security-Policy' : 'Content-Security-Policy-Report-Only'
}

export function webSecurityHeaders(mode: CspMode): Record<string, string> {
  return { ...BASE_SECURITY_HEADERS, [cspHeaderName(mode)]: CSP_POLICY }
}
