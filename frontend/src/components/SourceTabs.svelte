<script lang="ts">
  import { SOURCES } from '../api';
  import type { Forecast, SourceKey } from '../api';
  import { dayOn } from '../forecast';
  import { en, fmtT, t } from '../locale';

  let { forecast, active, date }: { forecast: Forecast; active: SourceKey; date?: string } = $props();
</script>

<div class="srcs" role="group" aria-label={t('sources')}>
  {#each SOURCES as key (key)}
    {@const source = forecast.sources[key]}
    {#if source}
      {@const day = date ? dayOn(source, date) : null}
      {@const range = day ? fmtT(day.temp_max_c) + ' / ' + fmtT(day.temp_min_c) : '—'}
      {@const reading = source.current?.temp_c != null ? fmtT(source.current.temp_c) : t('noData')}
      <button class="src" class:sel={key === active} data-src={key} aria-pressed={key === active}
        disabled={!source.available} title={en(source.reason) || ''}>
        {en(source.label)}<b>{source.available ? (date ? range : reading) : en(source.reason) || t('noData')}</b>
      </button>
    {/if}
  {/each}
</div>
