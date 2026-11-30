<script lang="ts">
  import type { Current, Day } from '../api';
  import type { Precipitation } from '../forecast';
  import { cond, fmtT, t, tf } from '../locale';
  import Icon from './Icon.svelte';

  let { current, today, precipitation, estimated }:
    { current: Current; today: Day | null; precipitation: Precipitation | null; estimated?: boolean } = $props();
</script>

<div class="t">{fmtT(current.temp_c).replace(/^\+/, '')}</div>
<div class="cond sr">{cond(current)}</div>
{#if estimated}<div class="feels">{t('hourEstimate')}</div>{/if}
{#if today?.temp_max_c != null}
  <div class="sub sr"><span class="hi">{fmtT(today.temp_max_c)}</span> / <span class="lo">{fmtT(today.temp_min_c)}</span></div>
{/if}
{#if current.feels_like_c != null}
  <div class="feels">{tf('feels', fmtT(current.feels_like_c))}</div>
{/if}
{#if precipitation}
  <div class="hero-precip"><Icon name={'rail-' + precipitation.kind}/><span>{precipitation.text}</span></div>
{/if}
