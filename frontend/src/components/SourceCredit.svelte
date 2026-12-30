<script lang="ts">
  import type { Forecast, SourceKey } from '../api';
  import { visibleTime } from '../clock.svelte';
  import { dayOn } from '../forecast';
  import { ago, clockTime, t } from '../locale';
  import { creditsUrl, OPEN_METEO, sourceName } from '../source-credits';

  let { forecast, active, date }: { forecast: Forecast; active: SourceKey; date?: string } = $props();
  const selected = $derived(forecast.sources[active]);
  const openMeteo = $derived(forecast.sources.openmeteo);
  const openMeteoReading = $derived(
    openMeteo?.available &&
      openMeteo.supported !== false &&
      (date ? dayOn(openMeteo, date) != null : openMeteo.current?.temp_c != null)
  );
</script>

<div class="source-credit" class:screenfoot={date}>
  <a class="source-details" href={creditsUrl(active, forecast.place)} target="_blank" rel="noopener">
    <span>{t('forecastSource')}</span>
    <strong>{sourceName(active, selected.label)}</strong>
  </a>
  <div class="source-meta">
    {#if active === 'openmeteo' || openMeteoReading}
      <span
        >{t(active === 'openmeteo' ? 'dataFrom' : 'comparisonData')}
        <a href={OPEN_METEO} target="_blank" rel="noopener noreferrer">
          <span>Open-Meteo</span><span aria-hidden="true">↗</span>
        </a>
      </span>
    {/if}
    {#if selected.site_label}<span>{selected.site_label}</span>{/if}
    {#if active === 'metno'}<span>CC BY 4.0 · {t('sampledRange')}</span>{/if}
    {#if date && Number.isFinite(visibleTime(forecast.fetched_at))}
      <time datetime={forecast.fetched_at}
        >{ago(visibleTime(forecast.fetched_at))} · {clockTime(new Date(forecast.fetched_at))}</time
      >
    {/if}
    {#if !date}
      <a class="source-directory" href={creditsUrl()}>{t('allSources')}</a>
    {/if}
  </div>
</div>
