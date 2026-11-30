<script lang="ts">
  import type { City, PlaceChoice, Region, SearchCity } from '../api';
  import { EN, placeName, t, tf } from '../locale';

  const regions: Region[] = ['EU', 'AS', 'AF', 'AM', 'OC'];
  let { cities, capitals, recent, saved, found, searching, message, chosen, gps, region, regionMessage }: {
    cities: City[]; capitals: SearchCity[]; recent: PlaceChoice[]; saved: PlaceChoice[]; found: SearchCity[];
    searching: boolean; message: string; chosen?: string; gps: boolean;
    region: Region | ''; regionMessage: string;
  } = $props();
</script>

{#snippet rowContent(city: PlaceChoice)}
  {@const subtitle = EN ? city.subtitle_en : city.subtitle}
  <span>{placeName(city)}{#if subtitle}<small class="sub">{subtitle}</small>{/if}</span>
  {#if city.slug === chosen && !gps}
    <svg class="tick" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>
  {/if}
{/snippet}

{#snippet row(city: PlaceChoice, kind: string, key: string | number)}
  {@const selected = city.slug === chosen && !gps}
  {@const bookmarked = saved.some(place => place.slug === city.slug)}
  <li class:sel={selected} data-find={kind === 'find' ? key : undefined}
    data-saved={kind === 'saved' ? key : undefined} data-recent={kind === 'recent' ? key : undefined}
    data-capital={kind === 'capital' ? key : undefined} data-slug={kind === 'slug' ? key : undefined}>
    <button class="nm" aria-current={selected ? 'true' : undefined}>{@render rowContent(city)}</button>
    <button type="button" class="bookmark" data-bookmark={city.slug} aria-pressed={bookmarked}
      aria-label={tf('saveCity', placeName(city))}>
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 4h10a1 1 0 0 1 1 1v15l-6-4-6 4V5a1 1 0 0 1 1-1z"/></svg>
    </button>
  </li>
{/snippet}

{#if searching}
  {#if found.length}
    <h3>{t('found')}</h3>
    <ul class="group">
      {#each found as city, index}
        {@render row(city, 'find', index)}
      {/each}
    </ul>
  {:else}
    <div class="empty">{t(message || 'nothing')}</div>
  {/if}
{:else}
  {#if saved.length}
    <h3 class="my-cities-heading">{t('myCities')}</h3>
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
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>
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
