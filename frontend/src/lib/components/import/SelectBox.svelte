<script lang="ts">
	import type { Selection, Selectable } from '#lib/import/selection.svelte.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		selection,
		card,
		order,
		file
	}: { selection: Selection; card: Selectable; order: Selectable[]; file: string } = $props();
</script>

<label class="flex min-h-11 items-center gap-2 text-sm">
	<input
		type="checkbox"
		class="size-5 shrink-0"
		checked={selection.has(card.id)}
		onclick={(event) => selection.toggle(card, order, event.shiftKey)}
	/>
	<span class="truncate">{m.select_file({ file })}</span>
</label>
