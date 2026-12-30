import { expect, test } from 'vitest';
import { outOfDate, readingExpired } from '../src/forecast';

test('marks a forecast stale at one hour', () => {
  expect(outOfDate('1970-01-01T00:00:00Z', false, 3599999)).toBe(false);
  expect(outOfDate('1970-01-01T00:00:00Z', false, 3600000)).toBe(true);
});

test('only Open-Meteo uses the one-hour reading window', () => {
  const now = 7200000;
  expect(readingExpired('openmeteo', 3601, now)).toBe(false);
  expect(readingExpired('openmeteo', 3600, now)).toBe(true);
  expect(readingExpired('openmeteo', 7500, now)).toBe(false);
  expect(readingExpired('openmeteo', 7501, now)).toBe(true);
  expect(readingExpired('openmeteo', undefined, now)).toBe(true);
  expect(readingExpired('eccc', 3600, now)).toBe(false);
});
