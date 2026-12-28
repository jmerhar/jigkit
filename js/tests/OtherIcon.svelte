<!-- A second stand-in icon, told apart from Icon.svelte by its test id. -->
<script lang="ts">
  let props: Record<string, unknown> = $props();
</script>

<svg class="icon" data-testid="other-icon" {...props}></svg>
