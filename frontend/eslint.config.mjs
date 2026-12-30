import js from '@eslint/js';
import svelte from 'eslint-plugin-svelte';
import globals from 'globals';
import ts from 'typescript-eslint';

export default [
  {
    ignores: [
      'frontend/node_modules/**',
      'frontend/coverage/**',
      'frontend/test-results/**',
      'frontend/src/api.generated.ts',
      'static/app.js',
    ],
  },
  js.configs.recommended,
  ...ts.configs.recommended.map(config => ({ ...config, files: ['**/*.ts', '**/*.svelte'] })),
  // Keep Svelte compiler diagnostics in svelte-check. Component props use
  // reactive let bindings and static lists need no identity-based updates.
  ...svelte.configs.base,
  {
    files: ['**/*.svelte', '**/*.svelte.ts'],
    languageOptions: { parserOptions: { parser: ts.parser } },
    rules: {
      'prefer-const': 'off', // Svelte requires let for reactive $props().
      'svelte/no-at-html-tags': 'error',
      'svelte/no-at-debug-tags': 'error',
      'svelte/no-dupe-else-if-blocks': 'error',
      'svelte/no-unused-props': 'error',
      'svelte/valid-each-key': 'error',
    },
  },
  { files: ['frontend/**/*.mjs'], languageOptions: { globals: globals.node } },
  { files: ['static/debug.js'], languageOptions: { globals: globals.browser } },
  {
    files: ['static/sw.js'],
    languageOptions: { globals: { ...globals.serviceworker, __BUILD_VERSION__: 'readonly' } },
  },
  { rules: { 'no-empty': 'error' } },
];
