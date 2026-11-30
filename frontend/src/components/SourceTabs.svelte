<script lang="ts">
  import { SOURCES } from '../api';
  import type { Forecast, SourceKey } from '../api';
  import { dayOn } from '../forecast';
  import { en, fmtT, t, tf } from '../locale';
  import { creditsUrl, OPEN_METEO, sourceName } from '../source-credits';

  let { forecast, active, date }: { forecast: Forecast; active: SourceKey; date?: string } = $props();
  const options = $derived(SOURCES.filter(key => forecast.sources[key]
    && forecast.sources[key].supported !== false));
  const selected = $derived(forecast.sources[active]);
  const openMeteo = $derived(forecast.sources.openmeteo);
  const openMeteoReading = $derived(openMeteo?.available && openMeteo.supported !== false
    && (date ? dayOn(openMeteo, date) != null : openMeteo.current?.temp_c != null));
</script>

{#if options.length > 1}
  <div class="srcs" role="group" aria-label={t('sources')} style:grid-template-columns={`repeat(${options.length}, minmax(0, 1fr))`}>
    {#each options as key (key)}
      {@const source = forecast.sources[key]}
      {@const day = date ? dayOn(source, date) : null}
      {@const range = day ? fmtT(day.temp_max_c) + ' / ' + fmtT(day.temp_min_c) : '—'}
      {@const reading = source.current?.temp_c != null ? fmtT(source.current.temp_c) : t('noData')}
      <button class="src" class:sel={key === active} data-src={key} aria-pressed={key === active}
        disabled={!source.available} title={en(source.reason) || ''}>
        {en(source.label)}<b>{source.available ? (date ? range : reading) : en(source.reason) || t('noData')}</b>
      </button>
    {/each}
  </div>
{/if}

<p class="source-credit">
  {#if active === 'openmeteo'}
    <a href={OPEN_METEO} target="_blank" rel="noopener noreferrer">{tf('dataFrom', 'Open-Meteo')}</a>
  {:else}
    <span>{sourceName(active, selected.label)}{active === 'metno' ? ' · CC BY 4.0' : ''}</span>
  {/if}
  {#if selected.site_label}<span> · {selected.site_label}</span>{/if}
  {#if active === 'metno'}<span> · {t('sampledRange')}</span>{/if}
  <span class="sep" aria-hidden="true">·</span><a class="source-details" href={creditsUrl(active, forecast.place)}
    target="_blank" rel="noopener">{t('aboutSource')}</a>
  {#if active !== 'openmeteo' && openMeteoReading}
    <span class="sep" aria-hidden="true">·</span><a href={OPEN_METEO} target="_blank" rel="noopener noreferrer">Open-Meteo</a>
  {/if}
</p>
