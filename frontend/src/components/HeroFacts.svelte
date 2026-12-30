<script lang="ts">
  import type { Current } from '../api';
  import { EN, shortDir, t, WIND_DIRECTIONS, windValue, windUnit } from '../locale';

  let { current }: { current: Current } = $props();
  const direction = $derived(WIND_DIRECTIONS[current.wind_dir || '']);
  const speed = $derived(
    current.wind_ms != null
      ? windValue(current.wind_ms) + ' ' + windUnit()
      : current.wind_dir === 'штиль'
        ? shortDir(current.wind_dir)
        : '—'
  );
</script>

<div
  ><dt
    >{t('wind')}{#if direction}<span aria-hidden="true">{' · ' + direction[EN]}</span>
      <span class="sr">{' ' + (EN ? direction[2] : current.wind_dir)}</span>{/if}</dt
  ><dd>{speed}</dd></div
>
<div><dt>{t('humidity')}</dt><dd>{current.humidity_pct != null ? Math.round(current.humidity_pct) + '%' : '—'}</dd></div
>
<div
  ><dt>{t('pressure')}</dt><dd
    >{current.pressure_mmhg != null ? Math.round(current.pressure_mmhg) + ' ' + t('mmHg') : '—'}</dd
  ></div
>
