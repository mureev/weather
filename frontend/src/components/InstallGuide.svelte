<script lang="ts">
  import { A2HS_ICON, t } from '../locale';
</script>

<div class="install-guide">
  <div class="install-intro"
    ><img src={A2HS_ICON} width="48" height="48" alt="" />
    <p>{t('a2hsWhy')}</p></div
  >
  <ol class="a2steps" role="list">
    {#each [1, 2, 3] as step (step)}
      <li
        ><span class="a2number" aria-hidden="true">{step}</span>
        <div><h3>{t('a2hsStep' + step)}</h3><p>{t('a2hsHint' + step)}</p></div>
        <svg viewBox="0 0 24 24" aria-hidden="true">
          {#if step === 1}
            <path d="M8.5 9.5H6v11h12v-11h-2.5M12 3.5v11M8.5 7 12 3.5 15.5 7" />
          {:else if step === 2}
            <rect x="3.5" y="3.5" width="17" height="17" rx="4.5" /><path d="M12 8v8M8 12h8" />
          {:else}
            <rect x="1.5" y="6" width="21" height="12" rx="6" /><path d="M16.5 12h0" stroke-width="7" />
          {/if}
        </svg>
      </li>
    {/each}
  </ol>
  <p class="install-help"><b>{t('a2hsMissingTitle')}</b> {t('a2hsMissing')}</p>
</div>
