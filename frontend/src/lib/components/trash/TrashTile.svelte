<script lang="ts">
	import { resolve } from '$app/paths';
	import Thumb from '#lib/components/Thumb.svelte';
	import SelectBox from '#lib/components/selection/SelectBox.svelte';
	import { m } from '#lib/paraglide/messages.js';
	import type { Selectable, Selection } from '#lib/selection.svelte.js';
	import type { TrashRef } from '#lib/trash/cards.js';

	let {
		position,
		sideId,
		editVersion,
		label,
		days,
		selection,
		card,
		order,
		mergedInto = null,
		mergedLink = false,
		restoreFirst = false
	}: {
		// 1-based place in its section, so a checkbox can say which one it is
		position: number;
		sideId: string;
		editVersion: number;
		// what the tile is, for people who cannot see the picture: "Photo deleted 19 Dec 2026"
		label: string;
		days: string;
		selection: Selection<TrashRef>;
		card: Selectable<TrashRef>;
		order: Selectable<TrashRef>[];
		// the photo a merge put this one in the trash for
		mergedInto?: string | null;
		// the photo it went into can be opened: it is not in the trash itself
		mergedLink?: boolean;
		// a later merge has to be undone first or together with this one
		restoreFirst?: boolean;
	} = $props();

	const selected = $derived(selection.has(card.id));
</script>

<li class="relative" data-testid="trash-tile">
	<div class="grid gap-1">
		<Thumb
			{sideId}
			{editVersion}
			alt=""
			class="relative aspect-square {selected
				? 'ring-3 ring-primary'
				: restoreFirst
					? 'ring-3 ring-amber-500'
					: ''}"
		/>
		<span class="grid px-1 text-xs text-muted-foreground">
			<span class="truncate">{label}</span>
			<span>{days}</span>
			{#if mergedInto && mergedLink}
				<a
					href={resolve('/photos/[id]', { id: mergedInto })}
					class="rounded-sm underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
					data-testid="merged-into"
				>
					{m.trash_merged_into()}
				</a>
			{/if}
			{#if mergedInto && !mergedLink}
				<span data-testid="merged-into">{m.trash_merged_into()}</span>
			{/if}
			{#if restoreFirst}
				<span class="font-medium text-foreground" data-testid="restore-first">
					{m.trash_restore_first()}
				</span>
			{/if}
		</span>
	</div>
	<div class="absolute top-0 left-0 rounded-br-lg bg-background/80 pl-2">
		<SelectBox {selection} {card} {order} label={m.select_photo({ position, label })} compact />
	</div>
</li>
