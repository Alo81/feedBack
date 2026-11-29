import { defineConfig } from '@playwright/test';

// The browser tests run against an isolated Docker stack (docker-compose.test.yml):
// its own port (8011), config volume and empty library, so they never touch a
// server you actually use on 8000. Some tests buy Shop items and save settings.
//
//   FEEDBACK_TEST_PORT  port for that stack (default 8011)
//   FEEDBACK_TEST_URL   test an already-running server instead; no stack is started
const port = process.env.FEEDBACK_TEST_PORT || '8011';
const externalUrl = process.env.FEEDBACK_TEST_URL;
const baseURL = externalUrl || `http://localhost:${port}`;

export default defineConfig({
  testDir: './tests/browser',
  fullyParallel: false,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: 1,
  // Never auto-open the HTML report: that blocks the terminal on failure.
  // Open it with `npx playwright show-report`.
  reporter: [['list'], ['html', { open: 'never' }]],
  use: {
    baseURL,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
    video: 'retain-on-failure',
  },
  projects: [
    {
      name: 'chromium',
      use: { browserName: 'chromium' },
    },
  ],
  webServer: externalUrl ? undefined : {
    // Foreground `up`: Playwright fails a webServer command that exits before
    // the URL answers, and `up -d` exits at once. The stack keeps running after
    // the tests (reused next time); `npm run test:stack:down` removes it.
    command: 'docker compose -p feedback-test -f docker-compose.yml -f docker-compose.test.yml up --build',
    url: baseURL,
    // The first build compiles vgmstream and can take several minutes.
    timeout: 15 * 60 * 1000,
    reuseExistingServer: !process.env.CI,
  },
});
