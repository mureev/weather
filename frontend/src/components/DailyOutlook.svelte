<script lang="ts">
  import type { Day } from '../api';
  import { dayLabel, forecastTitle } from '../forecast';
  import { cond, fmtT } from '../locale';
  import Icon from './Icon.svelte';

  let { days }: { days: Day[] } = $props();
  const entries = $derived(days.filter(day => day.temp_max_c != null));
</script>

{#if entries.length}
  <section class="card outlook">
    <h2 class="sr">{forecastTitle(entries.length)}</h2>
    {#each entries as day (day.date)}
      {@const label = dayLabel(day.date)}
      <button class="day" data-day={day.date}>
        <div class="d">{label.a}<small>{label.b}</small></div>
        <Icon name={day.icon} className="wi" />
        <span class="day-cond">{cond(day)}</span>
        <span class="range"
          ><span class="hi">{fmtT(day.temp_max_c)}</span>
          <span class="lo">{fmtT(day.temp_min_c)}</span></span
        >
        <svg class="go" viewBox="0 0 24 24" aria-hidden="true"><path d="M9 5l7 7-7 7" /></svg>
      </button>
    {/each}
  </section>
{/if}
