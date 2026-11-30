import { svelte } from '@sveltejs/vite-plugin-svelte';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

export default defineConfig({
  plugins: [svelte()],
  publicDir: false,
  build: {
    // The worker precaches the same relative URL on every deployment base.
    // Include every component in that one bundle so no chunk can expire
    // underneath an installed copy of the shell.
    lib: {
      entry: fileURLToPath(new URL('./src/main.ts', import.meta.url)),
      name: 'WeatherApp',
      formats: ['iife'],
      fileName: () => 'app.js',
    },
    outDir: fileURLToPath(new URL('../static/', import.meta.url)),
    emptyOutDir: false,
    target: ['es2022', 'safari16.4'],
    minify: true,
    reportCompressedSize: true,
  },
});
