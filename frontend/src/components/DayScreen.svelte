<script lang="ts">
  import type { Day, Forecast, ForecastSource, Hour, SourceKey } from '../api';
  import { landscape, sceneUrl, weatherScene } from '../art';
  import { cityToday, usesThreeHourCadence } from '../forecast';
  import { dayMetrics, dayParts } from '../day';
  import { cond, en, fmtT, t, tf } from '../locale';
  import HourlyForecast from './HourlyForecast.svelte';
  import Icon from './Icon.svelte';
  import SourceCredit from './SourceCredit.svelte';
  import SourceTabs from './SourceTabs.svelte';

  let {
    forecast,
    source,
    active,
    date,
    day,
    details,
    hours,
  }: {
    forecast: Forecast;
    source: ForecastSource;
    active: SourceKey;
    date: string;
    day: Day | null;
    details: Day | null;
    hours: Hour[];
  } = $props();

  const base = $derived(day ? weatherScene(day, 'day', day.temp_max_c) : '');
  const scene = $derived(landscape(base, forecast, date));
  const parts = $derived(dayParts(day));
  const metrics = $derived(dayMetrics(details || day));
  const cadence = $derived(usesThreeHourCadence(hours));
  const hasCurve = $derived(hours.filter(hour => hour.temp_c != null).length >= 2);
</script>

{#if day}
  <div class="dayhero" data-scene={scene}>
    <img
      src={sceneUrl(scene)}
      alt=""
      decoding="async"
      onerror={({ currentTarget }) => {
        const source = currentTarget.getAttribute('src');
        const shell = sceneUrl('');
        const fallback = sceneUrl(base);
        if (source !== shell) currentTarget.setAttribute('src', source === fallback ? shell : fallback);
      }}
    />
    {#if day.temp_max_c != null}
      <div class="r"
        ><span class="hi">{fmtT(day.temp_max_c)}</span>
        <span class="range-divider">/</span> <span class="lo">{fmtT(day.temp_min_c)}</span></div
      >
    {/if}
    <div class="day-condition"><Icon name={day.icon} /><div class="c">{cond(day)}</div></div>
  </div>
{/if}
<SourceTabs {forecast} {active} {date} />

{#if day}
  {#if parts.length}
    <section class="sheet-section">
      <h2>{t('parts')}</h2>
      {#each parts as part}
        <div class="part">
          <div class="n">{part.name}</div><Icon name={part.icon} className="wi" />
          <div class="tt">{part.temperature}</div>
          <div class="m"><b>{part.condition}</b> {part.note}</div>
        </div>
      {/each}
    </section>
  {/if}
  <HourlyForecast
    {hours}
    options={{ title: t(cadence ? 'threeHourly' : 'hourly'), step: cadence ? 3 : 1, markNow: date === cityToday() }}
  />
  {#if metrics.length}
    <section class="sheet-section">
      <h2>{t('details')}</h2>
      {#each metrics as { key, value, unit } (key)}
        <div class="metric"
          ><div class="k">{key}</div>
          <div class="v"
            >{value}{#if unit}<small>{unit}</small>{/if}</div
          ></div
        >
      {/each}
    </section>
  {/if}
  {#if !parts.length && !hasCurve && !metrics.length}
    <div class="card nodata">{t('dayOnlyRange')}</div>
  {/if}
{:else}
  <div class="card nodata">{tf('dayNoData', en(source.label))}</div>
{/if}
<SourceCredit {forecast} {active} {date} />
