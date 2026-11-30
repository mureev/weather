<script lang="ts">
  import type { Forecast, SourceKey } from '../api';
  import { dayOn } from '../forecast';
  import { ago, t, tf } from '../locale';
  import { creditsUrl, OPEN_METEO, sourceName } from '../source-credits';

  let { forecast, active, date }: { forecast: Forecast; active: SourceKey; date?: string } = $props();
  const selected = $derived(forecast.sources[active]);
  const openMeteo = $derived(forecast.sources.openmeteo);
  const openMeteoReading = $derived(openMeteo?.available && openMeteo.supported !== false
    && (date ? dayOn(openMeteo, date) != null : openMeteo.current?.temp_c != null));
</script>

<p class="source-credit" class:screenfoot={date}>
  <a class="source-details" href={creditsUrl(active, forecast.place)}
    target="_blank" rel="noopener">{active === 'openmeteo' ? t('aboutSource') : sourceName(active, selected.label)}</a>
  {#if active === 'openmeteo' || openMeteoReading}
    <a href={OPEN_METEO} target="_blank"
      rel="noopener noreferrer">{tf('dataFrom', 'Open-Meteo')}</a>
  {/if}
  {#if selected.site_label}<span>{selected.site_label}</span>{/if}
  {#if active === 'metno'}<span>CC BY 4.0 · {t('sampledRange')}</span>{/if}
  {#if date && forecast.fetched_at}<span>{ago(forecast.fetched_at)}</span>{/if}
</p>
