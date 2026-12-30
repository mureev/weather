import { readFileSync, readdirSync } from 'node:fs';
import { resolve } from 'node:path';

const files = root => readdirSync(root, { recursive: true }).map(name => root + '/' + name);
const expected = [
  ...files('src').filter(
    path => /\.(ts|js|svelte)$/.test(path) && !path.endsWith('.d.ts') && path !== 'src/api.generated.ts'
  ),
  ...files('../static').filter(path => path.endsWith('.js') && path !== '../static/app.js'),
];
const report = JSON.parse(readFileSync('coverage/coverage-final.json', 'utf8'));
for (const path of expected) {
  if (!Object.hasOwn(report, resolve(path))) throw new Error('Missing coverage for ' + path);
}
console.log('Coverage includes all ' + expected.length + ' browser sources');
