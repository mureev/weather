import { execFileSync } from 'node:child_process';
import { defineConfig } from '@playwright/test';

const [now, today] = execFileSync(
  'python3',
  ['-c', 'from tests.test_ui import FIXTURE_NOW, FIXTURE_DAY; print(FIXTURE_NOW.isoformat(), FIXTURE_DAY)'],
  { cwd: '..', encoding: 'utf8' }
)
  .trim()
  .split(' ');

export default defineConfig({
  testDir: './journeys',
  forbidOnly: true,
  workers: 1,
  reporter: [['list'], ['./journeys/required.ts']],
  metadata: { now },
  webServer: ['ok', 'down', 'degraded'].map((mode, index) => ({
    command: 'python3 -m tests.mock_server',
    cwd: '..',
    port: 18140 + index,
    env: { PORT: String(18140 + index), YW_MOCK: mode, YW_TODAY: today, YW_NOW: now },
    reuseExistingServer: false,
  })),
  use: { baseURL: 'http://127.0.0.1:18140/weather/', browserName: 'chromium' },
  projects: [
    { name: 'phone', use: { locale: 'en-US', colorScheme: 'dark', viewport: { width: 393, height: 852 } } },
    { name: 'desktop', use: { locale: 'ru-RU', colorScheme: 'light', viewport: { width: 1440, height: 900 } } },
  ],
});
