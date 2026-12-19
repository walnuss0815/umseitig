<script lang="ts" generics="T">
	import type { Selection, Selectable } from '#lib/selection.svelte.js';

	let {
		selection,
		card,
		order,
		label,
		compact = false
	}: {
		selection: Selection<T>;
		card: Selectable<T>;
		order: Selectable<T>[];
		label: string;
		// Only the checkbox shows, for tiles; the label stays for screen readers.
		compact?: boolean;
	} = $props();
</script>

<label class="flex min-h-11 items-center gap-2 text-sm">
	<input
		type="checkbox"
		class="size-5 shrink-0"
		checked={selection.has(card.id)}
		onclick={(event) => selection.toggle(card, order, event.shiftKey)}
	/>
	<span class={compact ? 'sr-only' : 'truncate'}>{label}</span>
</label>
