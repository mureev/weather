<script lang="ts">
  import type { Hour } from '../api';
  import { chart, type HourlyOptions } from '../forecast';
  import { cond, fmtT, num, shortTime, t } from '../locale';
  import Icon from './Icon.svelte';

  let { hours, options }: { hours: Hour[]; options?: HourlyOptions } = $props();
  const plot = $derived(chart(hours, options));
</script>

{#if plot}
  <section class="card hourly" class:has-wet={plot.runs.length > 0}>
    <h2 class={options?.title ? 'sheet-chart-title' : ''}>{options?.title || t('hoursTitle')}</h2>
    <button class="hour-step" type="button" data-hour-step="-1" aria-label={t('previousHours')} disabled>‹</button>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex: the horizontal scrollport is keyboard focusable -->
    <div class="hours" tabindex="0" aria-label={t('hourly')}>
      <div class="hstrip" style:--hours={plot.columns.length}>
        <svg
          class="hcurve"
          width={plot.width}
          height={plot.height}
          viewBox={'0 0 ' + plot.width + ' ' + plot.height}
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          <polygon points={plot.area} fill="var(--accent)" opacity=".08" />
          <polyline
            points={plot.line}
            fill="none"
            stroke="var(--accent)"
            stroke-width="2"
            vector-effect="non-scaling-stroke"
            stroke-linejoin="round"
            stroke-linecap="round"
          />
          {#each plot.points as [x, y] (x)}
            <circle
              cx={x}
              cy={y.toFixed(1)}
              r="2.5"
              fill="var(--bg)"
              stroke="var(--accent)"
              stroke-width="1.6"
              vector-effect="non-scaling-stroke"
            />
          {/each}
        </svg>
        {#each plot.columns as { hour, now, wet }}
          <div
            class="hour"
            class:now
            aria-current={now ? 'time' : undefined}
            data-wet={wet}
            data-at={hour.at}
            data-time={hour.time}
          >
            <Icon name={hour.icon} className="wi" /><span class="sr">{cond(hour)}</span>
            <div class="hv">{fmtT(hour.temp_c)}</div>
            <div class="hh">{shortTime(hour.time)}</div>
            <div class="hp">
              {#if hour.precip_prob}
                <span class="sr">{t('precipProb')}{' '}</span>{Math.round(hour.precip_prob)}%
              {:else if hour.precip_mm}
                <span class="sr">{t('precip')}{' '}</span>{num(hour.precip_mm)} {t('mm')}
              {/if}
            </div>
          </div>
        {/each}
        {#each plot.runs as { kind, start, end } (start)}
          <div
            class="wet-run"
            data-kind={kind}
            data-start={start}
            data-end={end}
            style:--wet-start={start}
            style:--wet-hours={end - start}
            aria-hidden="true"
          >
            <span><Icon name={'rail-' + kind} /></span></div
          >
        {/each}
      </div>
    </div>
    <button class="hour-step" type="button" data-hour-step="1" aria-label={t('nextHours')}>›</button>
  </section>
{/if}
