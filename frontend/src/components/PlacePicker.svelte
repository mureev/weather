<script lang="ts">
  import { onDestroy } from 'svelte';
  import { clearView } from '../dom';
  import { t } from '../locale';

  let { query, gps, canLocate }: { query: string; gps: boolean; canLocate: boolean } = $props();
  let results: HTMLDivElement;
  onDestroy(() => {
    if (results) clearView(results);
  });
</script>

<div class="place-tools">
  <label class="search-field">
    <svg
      viewBox="0 0 24 24"
      aria-hidden="true"
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
    >
      <circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 4 4" />
    </svg>
    <input
      id="q"
      type="search"
      maxlength="64"
      aria-describedby="place-hint"
      placeholder={t('search')}
      aria-label={t('search')}
      autocomplete="off"
      autocorrect="off"
      spellcheck="false"
      enterkeyhint="search"
      value={query}
    />
  </label>
  {#if canLocate}
    <button
      type="button"
      class="geolink"
      data-act="geo"
      aria-current={gps ? 'location' : undefined}
      aria-label={t('nearby') + ' · ' + t('myLoc')}
      title={t('myLoc')}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 11l18-8-8 18-2-8-8-2z" /></svg>
      <span>{t('nearby')}</span>
    </button>
  {/if}
</div>
<p id="place-hint" class="sr">{t('citySearchHint')}</p>
<span class="sr" id="place-status" role="status"></span>
<span class="sr" id="saved-status" role="status"></span>
<div class="place-feedback">
  <div id="place-feedback" role="status" aria-atomic="true"></div>
  <button type="button" id="place-action" hidden>{t('placeRetry')}</button>
</div>
<div id="plist" bind:this={results}></div>
