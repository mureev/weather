import { execFileSync } from 'node:child_process';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { playwright } from '@vitest/browser-playwright';
import { defineConfig } from 'vitest/config';

export default defineConfig({
  publicDir: false,
  define: { __RECORDING__: execFileSync('python3', ['-m', 'tests.browser_payload'], { cwd: '..', encoding: 'utf8' }) },
  server: { fs: { allow: ['..'] } },
  plugins: [svelte()],
  test: {
    include: ['specs/**/*.test.ts'],
    browser: { enabled: true, headless: true, provider: playwright(), instances: [{ browser: 'chromium' }] },
    coverage: {
      provider: 'v8',
      allowExternal: true,
      include: ['src/**/*.{ts,svelte,js}', '../static/**/*.js'],
      exclude: ['**/*.d.ts', '**/api.generated.ts', '../static/app.js'],
      reporter: ['text', 'json'],
      thresholds: { lines: 70 },
    },
  },
});
