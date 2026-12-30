import { expect, test, vi } from 'vitest';

async function request(path: string, headers?: HeadersInit) {
  const request = new Request(path, { headers });
  const pending: Promise<unknown>[] = [];
  let result: Response | Promise<Response> | undefined;
  dispatchEvent(
    Object.assign(new Event('fetch'), {
      request,
      waitUntil: (task: Promise<unknown>) => pending.push(task),
      respondWith: (response: Response | Promise<Response>) => {
        result = response;
      },
    })
  );
  await Promise.all(pending);
  return result;
}

test('cache public readings and art without masking a failed refresh', async () => {
  vi.stubGlobal('__BUILD_VERSION__', 'test');
  vi.stubGlobal('registration', { scope: location.origin + '/weather/' });
  const claim = vi.fn();
  vi.stubGlobal('clients', { claim });
  const network = vi.fn(async () => new Response('fresh'));
  vi.stubGlobal('fetch', network);
  await import('./worker');
  const url = '/weather/api/weather?city=yoshkar-ola';
  const legacy = await caches.open('yw-abcdef012345-data');
  await legacy.put(url, new Response('previous'));
  const waitUntil = vi.fn();
  dispatchEvent(Object.assign(new Event('activate'), { waitUntil }));
  await waitUntil.mock.calls[0][0];
  expect(claim).toHaveBeenCalledOnce();
  expect(await caches.has('yw-abcdef012345-data')).toBe(false);
  expect(await (await caches.match(url))?.text()).toBe('previous');
  expect(await request(url, { Authorization: 'test' })).toBeUndefined();
  expect((await request('https://example.invalid/'))?.status).toBe(403);
  expect(network).not.toHaveBeenCalled();
  expect(await (await request(url))?.text()).toBe('fresh');
  network.mockResolvedValueOnce(new Response('private', { headers: { 'cache-control': 'no-store' } }));
  expect(await (await request(url))?.text()).toBe('private');
  const log = vi.spyOn(console, 'warn').mockImplementation(() => undefined);
  const write = vi
    .spyOn(Cache.prototype, 'put')
    .mockRejectedValueOnce(new DOMException('private', 'QuotaExceededError'));
  network.mockResolvedValueOnce(new Response('uncached'));
  expect(await (await request(url))?.text()).toBe('uncached');
  write.mockRestore();
  expect(log.mock.calls).toEqual([['cache data', 'QuotaExceededError']]);
  log.mockClear();
  network.mockRejectedValue(new TypeError('offline'));
  expect(await (await request(url))?.text()).toBe('fresh');
  expect(log.mock.calls).toEqual([['fetch data', 'TypeError']]);
  log.mockRestore();
  const refresh = await request(url, { 'X-Weather-Refresh': '1' });
  expect(refresh?.status).toBe(503);
  expect(refresh?.headers.get('X-Weather-Offline')).toBe('1');
  const scene = '/weather/scenes/v3/sunny.webp';
  network.mockResolvedValueOnce(new Response('art', { headers: { 'Content-Type': 'image/webp' } }));
  expect(await (await request(scene))?.text()).toBe('art');
  expect(await (await request(scene))?.text()).toBe('art');
  expect((await request('/weather/scenes/v3/winter-overcast.webp'))?.status).toBe(404);
});
