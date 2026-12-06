<script lang="ts">
  import { t } from '../locale';
  import { creditsUrl } from '../source-credits';

  let { awaitingPlace = false }: { awaitingPlace?: boolean } = $props();
</script>

<div class="err" class:card={!awaitingPlace}>
  {#if !awaitingPlace}<p>{t('noWeather')}</p>{/if}
  <a class="source-directory" href={creditsUrl()}>{t('allSources')}</a>
</div>
