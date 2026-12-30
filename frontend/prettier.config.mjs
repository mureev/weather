import * as svelte from 'prettier-plugin-svelte';

export default {
  printWidth: 120,
  singleQuote: true,
  trailingComma: 'es5',
  arrowParens: 'avoid',
  plugins: [svelte],
  overrides: [{ files: '*.svelte', options: { parser: 'svelte', htmlWhitespaceSensitivity: 'strict' } }],
};
