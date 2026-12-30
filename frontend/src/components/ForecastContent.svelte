<script lang="ts">
  import type { Forecast, ForecastSource, SourceKey } from '../api';
  import DailyOutlook from './DailyOutlook.svelte';
  import HourlyForecast from './HourlyForecast.svelte';
  import InstallOffer from './InstallOffer.svelte';
  import SourceCredit from './SourceCredit.svelte';
  import SourceTabs from './SourceTabs.svelte';

  let {
    forecast,
    active,
    source,
    offer,
  }: {
    forecast: Forecast;
    active: SourceKey;
    source: ForecastSource;
    offer: 'direct' | 'guide' | null;
  } = $props();
</script>

<SourceTabs {forecast} {active} />
<HourlyForecast hours={source.hourly || []} />
{#if offer}
  <InstallOffer direct={offer === 'direct'} />
{/if}
<DailyOutlook days={source.daily || []} />
<SourceCredit {forecast} {active} />
