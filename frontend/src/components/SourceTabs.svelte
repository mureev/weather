<script lang="ts">
  import { BASE, SOURCES } from '../api';
  import type { Forecast, SourceKey } from '../api';
  import { dayOn } from '../forecast';
  import { en, fmtT, t } from '../locale';

  let { forecast, active, date }: { forecast: Forecast; active: SourceKey; date?: string } = $props();
  const credits = { eccc: 'Environment and Climate Change Canada', dwd: 'Deutscher Wetterdienst · MOSMIX',
    metno: 'MET Norway · CC BY 4.0' };
  const options = $derived(SOURCES.filter(key => forecast.sources[key]
    && forecast.sources[key].supported !== false));
</script>

{#if options.length === 1}
  <div class="source-credit">{en(forecast.sources[active].label)}</div>
{:else}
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

{#if !date && (active === 'eccc' || active === 'dwd' || active === 'metno')}
  <div class="source-credit"><a href={BASE + 'credits/' + active}
    target="_blank" rel="noopener noreferrer">{credits[active]}</a>
    {#if active === 'metno'}<span> · {t('sampledRange')}</span>{/if}
    {#if forecast.sources[active].site_label}<span> · {forecast.sources[active].site_label}</span>{/if}
  </div>
{/if}
