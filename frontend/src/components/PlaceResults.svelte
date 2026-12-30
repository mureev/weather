<script lang="ts">
  import type { PlaceChoice, Region } from '../api';
  import type { createPlaceResults } from '../place-results.svelte';
  import { creditsUrl, GEONAMES, OPEN_METEO, sourceName } from '../source-credits';
  import { visibleTime } from '../clock.svelte';
  import { outOfDate, readingExpired } from '../forecast';
  import { units } from '../storage';
  import Icon from './Icon.svelte';
  import { EN, LOCALE, fmtT, placeName, t, tf } from '../locale';

  const regions: Region[] = ['EU', 'AS', 'AF', 'AM', 'OC'];
  let { model }: { model: ReturnType<typeof createPlaceResults> } = $props();
  let {
    cities,
    capitals,
    recent,
    saved,
    found,
    searching,
    message,
    chosen,
    gps,
    region,
    regionMessage,
    readings,
    refreshingCities,
  } = $derived(model.data);

  function updatedAt(at: string) {
    const date = new Date(at);
    const older = date.toDateString() !== new Date().toDateString();
    return date.toLocaleString(LOCALE, {
      day: older ? 'numeric' : undefined,
      month: older ? 'short' : undefined,
      hour: '2-digit',
      minute: '2-digit',
    });
  }
</script>

{#snippet rowContent(city: PlaceChoice)}
  {@const subtitle = EN ? city.subtitle_en : city.subtitle}
  <span
    >{placeName(city)}{#if subtitle}<small class="sub">{subtitle}</small>{/if}</span
  >
  {#if city.slug === chosen && !gps}
    <svg class="tick" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5" /></svg>
  {/if}
{/snippet}

{#snippet row(city: PlaceChoice, kind: string, key: string | number)}
  {@const selected = city.slug === chosen && !gps}
  {@const bookmarked = saved.some(place => place.slug === city.slug)}
  {@const reading = kind === 'saved' && readings[city.slug]}
  <li
    class:sel={selected}
    class:has-source={reading && !!reading.source}
    data-find={kind === 'find' ? key : undefined}
    data-saved={kind === 'saved' ? key : undefined}
    data-recent={kind === 'recent' ? key : undefined}
    data-capital={kind === 'capital' ? key : undefined}
    data-slug={kind === 'slug' ? key : undefined}
  >
    <button class="nm" aria-current={selected ? 'true' : undefined}
      >{@render rowContent(city)}
      {#if reading}
        {@const stale = outOfDate(reading.at, reading.stale) || readingExpired(reading.source, reading.observed)}
        <span class="city-reading">
          <span
            >{#if reading.icon}<Icon name={reading.icon} />{/if}{fmtT(reading.temp)}{units.temperature}</span
          >
          {#if Number.isFinite(visibleTime(reading.at))}<time datetime={reading.at}
              >{stale ? t('stale') + ' · ' : ''}{tf('updated', updatedAt(reading.at))}</time
            >{:else if stale}<small>{t('stale')}</small>{/if}
        </span>
      {/if}
    </button>
    <button
      type="button"
      class="bookmark"
      data-bookmark={city.slug}
      aria-pressed={bookmarked}
      aria-label={tf('saveCity', placeName(city))}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4h10a1 1 0 0 1 1 1v15l-6-4-6 4V5a1 1 0 0 1 1-1z" /></svg>
    </button>
    {#if reading && reading.source}
      {@const source = reading.source}
      <a
        class="saved-source"
        href={source === 'openmeteo' ? OPEN_METEO : creditsUrl(source, city)}
        target="_blank"
        rel="noopener noreferrer">{sourceName(source, source)}</a
      >
    {/if}
  </li>
{/snippet}

{#if searching}
  {#if found.length}
    <h3>{t('found')}</h3>
    <ul class="group">
      {#each found as city, index (`${city.slug}:${index}`)}
        {@render row(city, 'find', index)}
      {/each}
    </ul>
    {@render placeCredit()}
  {:else}
    <div class="empty">{t(message || 'nothing')}</div>
  {/if}
{:else}
  {#if saved.length}
    <div class="place-section">
      <h3>{t('myCities')}</h3>
      <button id="refresh-cities" aria-disabled={refreshingCities}>
        {t(refreshingCities ? 'refreshing' : 'refresh')}
      </button>
    </div>
    <ul class="group my-cities">
      {#each saved as city (city.slug)}
        {@render row(city, 'saved', city.slug)}
      {/each}
    </ul>
  {/if}
  {#if recent.length}
    <h3>{t('recentPlaces')}</h3>
    <ul class="group">
      {#each recent as city (city.slug)}
        {@render row(city, 'recent', city.slug)}
      {/each}
    </ul>
  {/if}
  <div class="place-section">
    <h3>{t('worldCapitals')}</h3>
    <label class="region-filter">
      <span class="sr">{t('region')}</span>
      <select id="place-region" value={region}>
        <option value="">{t('featured')}</option>
        {#each regions as code (code)}
          <option value={code}>{t(code)}</option>
        {/each}
      </select>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>
    </label>
  </div>
  {#if regionMessage}
    <p class="empty" role="status">{t(regionMessage)}</p>
  {:else}
    <ul class="group capital-list">
      {#each capitals as city (city.slug)}
        {@render row(city, 'capital', city.slug)}
      {/each}
    </ul>
    {#if capitals.length}{@render placeCredit()}{/if}
  {/if}
  {#if cities.length && !region}
    <h3>{t('localCities')}</h3>
    <ul class="group">
      {#each cities as city (city.slug)}
        {@render row(city, 'slug', city.slug)}
      {/each}
    </ul>
  {/if}
{/if}

{#snippet placeCredit()}
  <p class="place-credit">{t('cityData')} · <a href={GEONAMES} target="_blank" rel="noopener noreferrer">GeoNames</a></p
  >
{/snippet}
