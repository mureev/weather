<script lang="ts">
  import { t } from '../locale';
  import { units, WIND_UNITS } from '../storage';
</script>

<fieldset class="unit-options">
  <legend>{t('temperature')}</legend>
  <div class="unit-choices">
    {#each ['C', 'F'] as unit}
      <label
        ><input
          class="sr"
          id={'unit-' + unit}
          type="radio"
          name="temperature"
          value={unit}
          checked={units.temperature === unit}
        />°{unit}</label
      >
    {/each}
  </div>
</fieldset>
<fieldset class="unit-options">
  <legend>{t('wind')}</legend>
  <div class="unit-choices">
    {#each Object.keys(WIND_UNITS) as unit}
      <label
        ><input class="sr" id={'unit-' + unit} type="radio" name="wind" value={unit} checked={units.wind === unit} />{t(
          unit
        )}</label
      >
    {/each}
  </div>
</fieldset>
