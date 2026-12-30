import { expect, test } from 'vitest';
import { visibleTime } from '../src/clock.svelte';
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

test('rejects unusable fetch dates and allows at most five minutes of clock skew', () => {
  expect(outOfDate('1970-01-01T01:05:00+01:00', false, 0)).toBe(false);
  expect(outOfDate('1970-01-01T00:05:00.001Z', false, 0)).toBe(true);
  for (const at of [undefined, 'bad', '1970-01-01T00:00:00', { toString: null } as unknown as string]) {
    expect(outOfDate(at, false, 0)).toBe(true);
  }
  expect(readingExpired('openmeteo', { valueOf: null, toString: null } as unknown as number, 0)).toBe(true);
});

test('shows the original timestamp only once the clock catches up', () => {
  const at = '1970-01-01T00:05:00Z';
  expect(visibleTime(at, 299999)).toBeNaN();
  expect(visibleTime(at, 300000)).toBe(300000);
  expect(visibleTime('2026-02-29T00:00:00Z', Infinity)).toBeNaN();
  expect(visibleTime('2026-01-01T24:00:00Z', Infinity)).toBeNaN();
});
