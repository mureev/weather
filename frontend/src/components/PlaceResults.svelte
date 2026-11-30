<script lang="ts">
  import type { City, SearchCity } from '../api';
  import { EN, placeName, t } from '../locale';

  let { cities, found, searching, message, chosen, gps, canLocate }: {
    cities: City[]; found: SearchCity[]; searching: boolean; message: string;
    chosen?: string; gps: boolean; canLocate: boolean;
  } = $props();
</script>

{#if canLocate}
  <button class="geolink" data-act="geo">
    <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="3.2"/>
      <circle cx="12" cy="12" r="8"/><path d="M12 1.5V4M12 20v2.5M1.5 12H4M20 12h2.5"/>
    </svg>
    <span>{t('myLoc')}</span>{#if gps}<span class="on">{t('on')}</span>{/if}
  </button>
{/if}
{#if searching}
  <h3>{t('found')}</h3>
  {#if found.length}
    <ul class="group">
      {#each found as city, index}
        {@const subtitle = EN ? city.subtitle_en : city.subtitle}
        <li data-find={index}><button class="nm"><span>{placeName(city)}{#if subtitle}
          <small class="sub">{subtitle}</small>{/if}</span></button></li>
      {/each}
    </ul>
  {:else}
    <div class="empty">{t(message || 'nothing')}</div>
  {/if}
{:else}
  <h3>{t('cities')}</h3>
  <ul class="group">
    {#each cities as city (city.slug)}
      {@const selected = city.slug === chosen && !gps}
      <li data-slug={city.slug} class:sel={selected}>
        <button class="nm" aria-current={selected ? 'true' : undefined}>
          <span>{placeName(city)}</span>{#if selected}<svg class="tick" viewBox="0 0 24 24"
            aria-hidden="true"><path d="M4 12.5l5 5L20 6.5"/></svg>{/if}
        </button>
      </li>
    {/each}
  </ul>
{/if}
