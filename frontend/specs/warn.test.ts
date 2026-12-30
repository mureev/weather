import { expect, test, vi } from 'vitest';
import { hoursOn } from '../src/forecast';
import { warn } from '../src/warn';

test('report repeated failures without disclosing error details', () => {
  const log = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
  try {
    const failure = new Error('private');
    failure.name = '/weather/api/search?q=private';
    warn('search', failure);
    warn('search', failure);
    expect(log.mock.calls).toEqual([
      ['search', 'unknown'],
      ['search', 'unknown'],
    ]);
    log.mockClear();
    const labelled = { time: '2026-01-02T03:04' };
    const epoch = { time: '03:04', at: 1767323040 };
    expect(hoursOn([epoch, epoch, labelled], '2026-01-02', 'invalid')).toEqual([labelled]);
    expect(log.mock.calls).toEqual([['filter hours', 'RangeError']]);
    const broken = JSON.parse('{"time":"03:04","at":{"toString":null}}');
    expect(hoursOn([broken, labelled], '2026-01-02', 'UTC')).toEqual([labelled]);
    expect(hoursOn([epoch], '2026-01-02', 'UTC')).toEqual([epoch]);
  } finally {
    log.mockRestore();
  }
});
