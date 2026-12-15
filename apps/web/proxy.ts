// Dev-server proxy: the browser calls /api/..., Vite forwards it to the API without "/api".
// In production Caddy does the same, so the web app always uses same-origin /api URLs.
import type { ProxyOptions } from 'vite'

export const API_PREFIX = '/api'

export function stripApiPrefix(path: string): string {
  return path.replace(/^\/api(?=\/|$)/, '') || '/'
}

export function apiProxy(target: string): Record<string, ProxyOptions> {
  return {
    '^/api(/|$)': {
      target,
      changeOrigin: true,
      rewrite: stripApiPrefix,
    },
  }
}
