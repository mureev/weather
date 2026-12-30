import type { Forecast } from '../src/api';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';

async function audit(page: Page) {
  await page.evaluate(() =>
    Promise.all(
      document
        .getAnimations()
        .filter(animation => animation.effect?.getTiming().iterations !== Infinity)
        .map(animation => animation.finished.catch(() => undefined))
    )
  );
  const results = await new AxeBuilder({ page }).analyze();
  expect(results.violations.map(({ id, nodes }) => [id, nodes.map(node => node.target)])).toEqual([]);
}

test.beforeEach(async ({ page }, info) => {
  await page.clock.setFixedTime(new Date(info.config.metadata.now));
  await page.goto('./');
  await expect(page.locator('#q')).toBeVisible();
  await audit(page);
});

function degrees(value: number) {
  const magnitude = Math.round(Math.abs(value));
  return (value < 0 && magnitude ? '−' : '') + magnitude + '°';
}

async function choose(page: Page) {
  const request = page.waitForResponse(r => r.url().includes('/api/weather?') && r.ok());
  await page.locator('[data-slug=yoshkar-ola] .nm').press('Enter');
  const data: Forecast = await (await request).json();
  await expect(page.locator('#city')).toHaveText(/Йошкар-Ола|Yoshkar-Ola/);
  const temp = data.sources[data.selected].current!.temp_c!;
  await expect(page.locator('#reading .t')).toHaveText(degrees(temp));
  await expect(page.locator('.day').first()).toHaveAttribute('data-day', data.sources[data.selected].daily[0].date);
  await expect(page.locator('#stamp')).not.toBeEmpty();
  await audit(page);
  return data;
}

test('@F1 choose a city when location and search fail', async ({ page }) => {
  const nearby = page.locator('.geolink');
  await expect(nearby).toHaveAccessibleName(/Nearby|Рядом/);
  await nearby.click();
  await expect(page.locator('#place-feedback')).not.toBeEmpty();
  await audit(page);
  await page.locator('#q').fill('zzzz-test-city');
  await expect(page.locator('#plist .empty')).toHaveText(/unavailable|недоступен/);
  await audit(page);
  await page.locator('#q').fill('Tokyo');
  await expect(page.locator('[data-find] .nm').first()).toContainText(/Tokyo|Токио/);
  await audit(page);
  await page.locator('#q').clear();
  await choose(page);
});

test('@F2 open today and return to the same day', async ({ page }) => {
  await choose(page);
  const day = page.locator('.day').first();
  await day.press('Enter');
  await expect(page.locator('#screen-title')).toContainText(/Today|Сегодня/);
  await expect(page.locator('#screen .part')).toHaveCount(4);
  await audit(page);
  await page.locator('#close').press('Enter');
  await expect(day).toBeFocused();
  await audit(page);
});

test('@F3 compare providers and identify the source', async ({ page }) => {
  const data = await choose(page);
  const other = degrees(data.sources.openmeteo.current!.temp_c!);
  const reading = page.locator('#reading .t');
  await expect(reading).not.toHaveText(other);
  const source = page.locator('#content [data-src=openmeteo]');
  await source.click();
  await expect(reading).toHaveText(other);
  await expect(source).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('.source-details')).toHaveAttribute('href', /credits\/openmeteo/);
  await audit(page);
  const popup = page.waitForEvent('popup');
  await page.locator('.source-details').click();
  const credit = await popup;
  await expect(credit.locator('h1')).toContainText('Open-Meteo');
  await audit(credit);
  await page.locator('.source-directory').click();
  await expect(page.locator('h1')).toContainText(/Sources|sources|Источники/);
  await audit(page);
});

test('@F4 keep and remove a saved city', async ({ page }) => {
  await page.locator('[data-slug=kazan] .bookmark').click();
  const saved = page.locator('[data-saved]');
  await expect(saved).toHaveCount(1);
  await audit(page);
  await page.reload();
  await expect(saved).toContainText(/Kazan|Казань/);
  await audit(page);
  await saved.locator('.nm').click();
  await expect(page.locator('#city')).toHaveText(/Kazan|Казань/);
  await audit(page);
  await page.locator('#btn-place').click();
  await saved.locator('.bookmark').click();
  await expect(saved).toHaveCount(0);
  await audit(page);
});

test('@F5 persist temperature units and switch language', async ({ page }) => {
  const data = await choose(page);
  const celsius = data.sources[data.selected].current!.temp_c!;
  const reading = page.locator('#reading .t');
  const before = await reading.innerText();
  await page.locator('#btn-units').click();
  await audit(page);
  await page.locator('label:has(#unit-F)').click();
  await page.locator('#close').click();
  await expect(reading).not.toHaveText(before);
  const after = degrees((celsius * 9) / 5 + 32);
  await expect(reading).toHaveText(after);
  await audit(page);
  const lang = await page.locator('html').getAttribute('lang');
  await page.locator('#btn-lang').click();
  await expect(page.locator('html')).not.toHaveAttribute('lang', lang!);
  await expect(reading).toHaveText(after);
  await audit(page);
});

test('@F6 install instructions and offline recovery', async ({ page, context }, info) => {
  await page.addInitScript(() => Object.defineProperty(navigator, 'standalone', { value: false }));
  await page.reload();
  const data = await choose(page);
  await page.locator('[data-act=a2hs]').click();
  await expect(page.locator('.install-guide')).toBeVisible();
  await audit(page);
  await page.locator('#close').click();
  await page.waitForFunction(() => !!navigator.serviceWorker.controller);
  const stamp = page.locator('#stamp');
  const time = (await stamp.innerText()).match(/\d{2}:\d{2}$/)![0];
  const now = new Date(info.config.metadata.now);
  await context.setOffline(true);
  await page.clock.setFixedTime(new Date(+now + 86400000));
  await page.reload();
  await expect(page.locator('#badge.stale')).toBeVisible();
  await expect(stamp).toBeVisible();
  await expect(stamp).toHaveText(/^(Data as of|Данные на) \d{1,2} [^,]+,? \d\d:\d\d$/);
  await expect(stamp).toContainText(time);
  await page.locator('#btn-refresh').click();
  await expect(page.locator('#refresh-status')).toHaveText(/connect|Нет связи/);
  await audit(page);
  await expect(page.locator('#reading .t')).toHaveText(degrees(data.sources[data.selected].current!.temp_c!));
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem('yw.payload')!).fetched_at);
  expect(await saved()).toBe(data.fetched_at);
  const updated = new Date(+now + 86400000).toISOString();
  await context.route(
    '**/api/weather?*',
    async route => {
      const response = await route.fetch();
      const next: Forecast = await response.json();
      next.fetched_at = updated;
      next.sources[next.selected].current!.temp_c = 12;
      await route.fulfill({ response, json: next });
    },
    { times: 1 }
  );
  const refresh = page.waitForResponse(
    r =>
      r.url().includes('/api/weather?') &&
      r.fromServiceWorker() &&
      r.request().headers()['x-weather-refresh'] === '1' &&
      r.ok()
  );
  await context.setOffline(false);
  await refresh;
  await expect(page.locator('#reading .t')).toHaveText('12°');
  await expect.poll(saved).toBe(updated);
  await expect(page.locator('#refresh-status')).toBeEmpty();
  await expect(page.locator('#badge.stale')).toHaveCount(0);
  await audit(page);
});

test('@F1 retry a cold start when no provider answers', async ({ page }) => {
  await page.goto('http://127.0.0.1:18141/weather/');
  await expect(page.locator('#q')).toBeVisible();
  await audit(page);
  await page.locator('[data-slug=yoshkar-ola] .nm').click();
  const failure = page.locator('#place-feedback');
  await expect(failure).toHaveText(/Forecast unavailable|Прогноз недоступен/);
  await audit(page);
  const retry = page.waitForResponse(r => r.url().includes('/api/weather?') && r.status() === 503);
  await page.locator('#place-action').click();
  await retry;
  await expect(failure).toHaveText(/Forecast unavailable|Прогноз недоступен/);
  await expect(page.locator('#reading .t')).toHaveCount(0);
  await audit(page);
});

test('@F3 show the remaining forecast when both page sources fail', async ({ page }) => {
  await page.goto('http://127.0.0.1:18142/weather/');
  await expect(page.locator('#q')).toBeVisible();
  await audit(page);
  await choose(page);
  await expect(page.locator('#content [data-src=yandex]')).toBeDisabled();
  await expect(page.locator('#content [data-src=openmeteo]')).toHaveAttribute('aria-pressed', 'true');
  await expect(page.locator('#badge.degraded')).toBeVisible();
  await audit(page);
});

test('@F2 keep the daily summary when details fail', async ({ page, context }) => {
  await choose(page);
  await context.route('**/api/day?*', route =>
    route.fulfill({
      status: 503,
      headers: { 'Retry-After': '60' },
      json: { detail: 'Day detail unavailable' },
    })
  );
  const detail = page.waitForResponse(r => r.url().includes('/api/day?') && r.status() === 503);
  await page.locator('.day').first().click();
  await detail;
  await expect(page.locator('#screen .part')).toHaveCount(4);
  await audit(page);
});
