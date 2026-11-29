# Browser Tests

This directory contains Playwright browser tests for FeedBack keyboard shortcuts.

## Prerequisites

1. **Docker**: the tests run against an isolated stack, `docker-compose.test.yml`
   layered on `docker-compose.yml` as project `feedback-test`. It has its own port
   (`http://localhost:8011`), its own config volume and an empty library
   (`.test-library/`, gitignored), so the tests never touch a server you actually
   use on port 8000. That matters: some tests buy Shop items and save settings.
   Playwright starts the stack by itself (`webServer` in `playwright.config.ts`)
   and reuses it if it is already running. The first build takes several minutes.
   To manage it by hand:
   ```bash
   npm run test:stack:up     # build + start in the background
   npm run test:stack:logs   # follow the server log
   npm run test:stack:down   # stop it and delete its config volume
   ```
   `lib/`, `static/`, `plugins/`, `data/` and `server.py` are bind-mounted, so
   frontend and content edits show up without a rebuild; restart the stack after a
   backend change. Set `FEEDBACK_TEST_PORT` to use another port,
   `FEEDBACK_TEST_LIBRARY` to mount a folder of songs, or `FEEDBACK_TEST_URL` to
   test an already-running server instead (no stack is started).

2. **Node.js installed**: Required for running Playwright tests
   ```bash
   node --version  # Should be v18 or higher
   ```

## Installation

Install dependencies:
```bash
npm install
```

Install Playwright browsers:
```bash
npm run install:playwright
```

## Running Tests

Run all tests:
```bash
npm test
```

Run tests in headed mode (watch the browser):
```bash
npm run test:headed
```

Debug tests with interactive inspector:
```bash
npm run test:debug
```

## Test Files

- `basic-load.spec.ts` - Basic app load and shortcut registry availability
- `check-errors.spec.ts` - Check for console errors
- `keyboard-shortcuts.spec.ts` - Comprehensive keyboard shortcut tests

## Writing Tests

Tests use Playwright's test API. Example:

```typescript
import { test, expect } from '@playwright/test';

test('my test', async ({ page }) => {
  await page.goto('/');
  await page.waitForSelector('.screen.active');
  
  // Interact with the page
  await page.keyboard.press('?');
  
  // Assert
  await expect(page.locator('#shortcuts-modal')).toBeVisible();
});
```

## Troubleshooting

### Container won't start
If the Docker container exits immediately, check the logs:
```bash
docker compose logs
```

Common issue: Missing dependencies. Rebuild the container:
```bash
docker compose build --no-cache
docker compose up -d
```

### Tests timeout
Increase timeout in `playwright.config.ts` if needed.

### LIBRARY_PATH not set
Make sure to set the LIBRARY_PATH environment variable:
```bash
LIBRARY_PATH=~/feedBack-library docker compose up -d
```

## CI/CD

In CI environments, Playwright will:
- Run tests in headless mode
- Retry failed tests up to 2 times
- Generate HTML report with screenshots/videos on failure
