<script lang="ts" generics="T">
	import type { Selection, Selectable } from '#lib/selection.svelte.js';

	let {
		selection,
		cards,
		label
	}: { selection: Selection<T>; cards: Selectable<T>[]; label: string } = $props();
</script>

<label class="flex min-h-11 items-center gap-2 text-sm">
	<input
		type="checkbox"
		class="size-5 shrink-0"
		checked={cards.length > 0 && cards.every((card) => selection.has(card.id))}
		onchange={(event) => selection.set(cards, event.currentTarget.checked)}
	/>
	{label}
</label>
