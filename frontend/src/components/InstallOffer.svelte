<script lang="ts">
  import { A2HS_ICON, t } from '../locale';
  let { direct }: { direct: boolean } = $props();
</script>

<div class="a2hs" role="region" aria-labelledby="a2t">
  <button class="go" data-act="a2hs">
    <img src={A2HS_ICON} width="40" height="40" alt="" />
    <span class="a2copy"
      ><span id="a2t">{t(direct ? 'a2hsApp' : 'a2hsTitle')}</span>
      <span class="a2action">{t(direct ? 'a2hsInstall' : 'a2hsHow')}</span></span
    >
  </button>
  <button class="x" data-act="a2hs-no" aria-label={t('a2hsNo')}>
    <svg viewBox="0 0 12 12" aria-hidden="true"><path d="M1 1l10 10M11 1l-10 10" /></svg>
  </button>
</div>
