<script lang="ts">
  let { name, className = '' }: { name?: string | null; className?: string } = $props();
</script>

<svg class={className} aria-hidden="true"
  ><use href={'#i-' + (name === 'freezing' ? 'sleet' : name || 'unknown')}></use></svg
>
