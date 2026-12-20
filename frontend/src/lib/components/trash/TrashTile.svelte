<script lang="ts">
	import { resolve } from '$app/paths';
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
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
		// a later merge has to be undone first or together with this one
		restoreFirst?: boolean;
	} = $props();

	const src = $derived(`/api/v1/sides/${sideId}/preview/400?v=${editVersion}`);
	// The preview may not exist (404); `failed` is per URL so a new version gets a try.
	let failedSrc = $state<string | null>(null);
	const selected = $derived(selection.has(card.id));
</script>

<li class="relative" data-testid="trash-tile">
	<div class="grid gap-1">
		<span
			class="relative block aspect-square overflow-hidden rounded-md bg-muted {selected
				? 'ring-3 ring-primary'
				: restoreFirst
					? 'ring-3 ring-amber-500'
					: ''}"
		>
			{#if src !== failedSrc}
				<img
					{src}
					alt=""
					loading="lazy"
					decoding="async"
					class="size-full object-contain"
					onerror={() => (failedSrc = src)}
				/>
			{:else}
				<span class="grid size-full place-items-center text-muted-foreground">
					<ImageOffIcon class="size-6" aria-hidden="true" />
				</span>
			{/if}
		</span>
		<span class="grid px-1 text-xs text-muted-foreground">
			<span class="truncate">{label}</span>
			<span>{days}</span>
			{#if mergedInto}
				<a
					href={resolve('/photos/[id]', { id: mergedInto })}
					class="rounded-sm underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
					data-testid="merged-into"
				>
					{m.trash_merged_into()}
				</a>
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
