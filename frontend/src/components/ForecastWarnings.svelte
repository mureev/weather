<script lang="ts">
  import { t, warnText } from '../locale';
  let { warnings, expanded }: { warnings: string[]; expanded: boolean } = $props();
</script>

<details open={expanded}
  ><summary>{t('whatsWrong')} · {warnings.length}</summary>
  <ul
    >{#each warnings as warning}<li>{warnText(warning)}</li>{/each}</ul
  >
</details>
