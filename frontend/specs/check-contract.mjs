import { readFileSync } from 'node:fs';
import { Spectral } from '@stoplight/spectral-core';
import { oas } from '@stoplight/spectral-rulesets';

const schema = JSON.parse(
  readFileSync(new URL('../../contracts/weather.openapi.json', import.meta.url), 'utf8'),
  (key, value) => {
    if (key === '$ref' && !value.startsWith('#/')) throw new Error('Expected a local reference');
    return value;
  }
);
if (schema.openapi !== '3.1.0') throw new Error('Review the rules for the new OpenAPI version');
const rule = 'oas3-unused-component';
const spectral = new Spectral();
spectral.setRuleset({ rules: { [rule]: oas.rules[rule] } });

const findings = await spectral.run(schema);
if (findings.length) {
  for (const { code, path, message } of findings) console.error(code, path.join('.'), message);
  process.exitCode = 1;
}

const probe = structuredClone(schema);
probe.components.schemas.UnusedProbe = { type: 'string' };
const result = await spectral.run(probe);
if (!result.some(item => item.code === rule && item.path.at(-1) === 'UnusedProbe')) {
  throw new Error('Spectral missed the unused component');
}
