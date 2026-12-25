import { defineConfig, devices } from '@playwright/test'
import { SITE } from './e2e/where'

// Needs `npm run backend` in another terminal, or e2e/stack.sh with STACK=1.
export default defineConfig({
  testDir: 'e2e',
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: true,
  workers: 4,
  forbidOnly: !!process.env.CI,
  reporter: 'list',
  use: {
    baseURL: SITE,
    channel: 'chrome',
    locale: 'vi-VN',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', testMatch: /.*\.spec\.ts/, use: { viewport: { width: 1280, height: 800 } } },
    {
      name: 'phone',
      testMatch: /(buy|gate|organizer|pages|trouble)\.spec\.ts/,
      use: { ...devices['Pixel 7'], channel: 'chrome' },
    },
    { name: 'seed', testMatch: /seed\.ts/ },
  ],
  // The files that get deployed, under their content policy. A dev server that runs already is used
  // instead: quicker while writing a test, but it checks no policy.
  webServer: process.env.STACK
    ? undefined
    : { command: 'npm run build && npm run preview', url: SITE, reuseExistingServer: true },
})
