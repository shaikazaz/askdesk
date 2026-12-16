// Browser tests (SPEC K2): every flow at phone (375x812) and desktop (1280x800) size, in
// Chromium and WebKit (Safari's engine). Run them with the docker compose "e2e" profile
// (see docker-compose.yml); they need the seeded e2e stack and Mailpit.
import { defineConfig, devices } from '@playwright/test'

const PHONE = { viewport: { width: 375, height: 812 }, hasTouch: true, isMobile: true }
const DESKTOP = { viewport: { width: 1280, height: 800 } }

export default defineConfig({
  testDir: './e2e',
  fullyParallel: false,
  workers: 1, // one browser at a time: the laptop has 8 GB RAM
  retries: process.env.CI ? 1 : 0,
  forbidOnly: !!process.env.CI,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['html', { open: 'never', outputFolder: 'playwright-report' }]],
  outputDir: 'test-results',
  use: {
    baseURL: process.env.E2E_BASE_URL ?? 'http://localhost:4173',
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },
  projects: [
    { name: 'chromium-phone', use: { ...devices['Desktop Chrome'], ...PHONE } },
    { name: 'chromium-desktop', use: { ...devices['Desktop Chrome'], ...DESKTOP } },
    { name: 'webkit-phone', use: { ...devices['Desktop Safari'], ...PHONE } },
    { name: 'webkit-desktop', use: { ...devices['Desktop Safari'], ...DESKTOP } },
  ],
})
