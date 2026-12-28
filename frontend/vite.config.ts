/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { apiProxy } from './proxy.ts'
import { parseCspMode, webSecurityHeaders } from './security-headers.ts'

// In Docker the API is at http://api:8000; on the laptop it is http://localhost:8000.
const apiTarget = process.env.VITE_API_PROXY_TARGET ?? 'http://localhost:8000'
// Docker on Windows does not pass file-change events into containers, so poll instead.
const usePolling = process.env.VITE_USE_POLLING === 'true'
// SPEC K2: never cache logged-in pages. The pages are built in the browser from API data
// (which is no-store too), and there is no service worker. Production: Caddy (SPEC J1)
// sends no-store for index.html and long caching only for the hashed /assets files.
export const NO_STORE_HEADERS = { 'Cache-Control': 'no-store' }
// SPEC I2: CSP_MODE=report-only|enforce (the e2e stack enforces it; production starts in
// report-only, DECISIONS D29).
const cspMode = parseCspMode(process.env.CSP_MODE)

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    strictPort: true,
    watch: usePolling ? { usePolling: true, interval: 500 } : undefined,
    proxy: apiProxy(apiTarget),
    headers: NO_STORE_HEADERS,
  },
  // `vite preview` serves the production build (used by the e2e tests).
  preview: {
    port: 4173,
    strictPort: true,
    // The e2e browser container reaches the preview server by its compose name.
    allowedHosts: ['web-e2e'],
    proxy: apiProxy(apiTarget),
    headers: { ...NO_STORE_HEADERS, ...webSecurityHeaders(cspMode) },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}', '*.test.ts'],
  },
})
