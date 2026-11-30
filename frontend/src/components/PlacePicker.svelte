<script lang="ts">
  import { onDestroy } from 'svelte';
  import { clearView } from '../dom';
  import { t } from '../locale';
  let { query }: { query: string } = $props();
  let results: HTMLDivElement;
  onDestroy(() => { if (results) clearView(results); });
</script>

<label class="search-field">
  <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-width="1.8" stroke-linecap="round">
    <circle cx="10.5" cy="10.5" r="6.5"/><path d="m15.5 15.5 4 4"/>
  </svg>
  <input id="q" type="search" placeholder={t('search')} aria-label={t('search')}
    autocomplete="off" autocorrect="off" spellcheck="false" enterkeyhint="search" value={query}>
</label>
<span class="sr" id="place-status" role="status"></span>
<div class="empty place-feedback" id="place-feedback" role="status"></div>
<div id="plist" bind:this={results}></div>
