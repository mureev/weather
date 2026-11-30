<script lang="ts">
  import type { City, PlaceChoice, Region, SearchCity } from '../api';
  import { EN, placeName, t } from '../locale';

  const regions: Region[] = ['EU', 'AS', 'AF', 'AM', 'OC'];
  let { cities, capitals, recent, found, searching, message, chosen, gps, region, regionMessage }: {
    cities: City[]; capitals: SearchCity[]; recent: PlaceChoice[]; found: SearchCity[];
    searching: boolean; message: string; chosen?: string; gps: boolean;
    region: Region | ''; regionMessage: string;
  } = $props();
</script>

{#snippet rowContent(city: PlaceChoice)}
  {@const subtitle = EN ? city.subtitle_en : city.subtitle}
  <span>{placeName(city)}{#if subtitle}<small class="sub">{subtitle}</small>{/if}</span>
  {#if city.slug === chosen && !gps}
    <svg class="tick" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>
  {:else}
    <svg class="place-arrow" viewBox="0 0 24 24" aria-hidden="true"><path d="m9 5 7 7-7 7"/></svg>
  {/if}
{/snippet}

{#if searching}
  {#if found.length}
    <h3>{t('found')}</h3>
    <ul class="group">
      {#each found as city, index}
        {@const selected = city.slug === chosen && !gps}
        <li data-find={index} class:sel={selected}><button class="nm" aria-current={selected ? 'true' : undefined}>{@render rowContent(city)}</button></li>
      {/each}
    </ul>
  {:else}
    <div class="empty">{t(message || 'nothing')}</div>
  {/if}
{:else}
  {#if recent.length}
    <h3>{t('recentPlaces')}</h3>
    <ul class="group">
      {#each recent as city (city.slug)}
        {@const selected = city.slug === chosen && !gps}
        <li data-recent={city.slug} class:sel={selected}><button class="nm" aria-current={selected ? 'true' : undefined}>{@render rowContent(city)}</button></li>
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
        {@const selected = city.slug === chosen && !gps}
        <li data-capital={city.slug} class:sel={selected}><button class="nm" aria-current={selected ? 'true' : undefined}>{@render rowContent(city)}</button></li>
      {/each}
    </ul>
  {/if}
  {#if cities.length && !region}
    <h3>{t('localCities')}</h3>
    <ul class="group">
      {#each cities as city (city.slug)}
        {@const selected = city.slug === chosen && !gps}
        <li data-slug={city.slug} class:sel={selected}><button class="nm" aria-current={selected ? 'true' : undefined}>{@render rowContent(city)}</button></li>
      {/each}
    </ul>
  {/if}
{/if}
