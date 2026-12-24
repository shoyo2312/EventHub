import { defineConfig, devices } from '@playwright/test'

// Needs `npm run backend` in another terminal.
export default defineConfig({
  testDir: 'e2e',
  timeout: 45_000,
  expect: { timeout: 10_000 },
  fullyParallel: true,
  workers: 4,
  reporter: 'list',
  use: {
    baseURL: 'http://localhost:3000',
    channel: 'chrome',
    locale: 'vi-VN',
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
  },
  projects: [
    { name: 'desktop', testMatch: /.*\.spec\.ts/, use: { viewport: { width: 1280, height: 800 } } },
    {
      name: 'phone',
      testMatch: /(buy|gate)\.spec\.ts/,
      use: { ...devices['Pixel 7'], channel: 'chrome' },
    },
    { name: 'seed', testMatch: /seed\.ts/ },
  ],
  // The files that get deployed, under their content policy. A dev server that runs already is used
  // instead: quicker while writing a test, but it checks no policy.
  webServer: {
    command: 'npm run build && npm run preview',
    url: 'http://localhost:3000',
    reuseExistingServer: true,
  },
})
