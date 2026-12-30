import { expect, test } from 'vitest';
import { outOfDate } from '../src/forecast';

test('marks a forecast stale at one hour', () => {
  expect(outOfDate('1970-01-01T00:00:00Z', false, 3599999)).toBe(false);
  expect(outOfDate('1970-01-01T00:00:00Z', false, 3600000)).toBe(true);
});
