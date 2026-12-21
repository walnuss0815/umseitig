<script lang="ts">
	import { untrack } from 'svelte';
	import { resolve } from '$app/paths';
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
	import ScrollTextIcon from '@lucide/svelte/icons/scroll-text';
	import type { PhotoItem, PhotoRef } from '#lib/api/client.js';
	import SelectBox from '#lib/components/selection/SelectBox.svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { formatDate } from '#lib/photos/dates.js';
	import { photoCard } from '#lib/photos/list.svelte.js';
	import { waitForPreview } from '#lib/previewPending.js';
	import { pageKey, type Selectable, type Selection } from '#lib/selection.svelte.js';

	let {
		photo,
		position,
		query,
		selection,
		order
	}: {
		photo: PhotoItem;
		// 1-based place in the grid, so a checkbox can say which photo it is
		position: number;
		// the filters as a URL query, handed on to the photo page for its previous/next
		query: string;
		selection: Selection<PhotoRef> | null;
		order: Selectable<PhotoRef>[];
	} = $props();

	const date = $derived(
		photo.date_value
			? formatDate(photo.date_value, photo.date_precision, photo.date_approximate)
			: null
	);
	const label = $derived(date ?? photo.date_text ?? m.grid_undated());
	const preview = $derived(
		`/api/v1/sides/${photo.front_side_id}/preview/400?v=${photo.front_edit_version}`
	);
	// A new edit version (a rotation) is rendered a moment later; until then the server sends the
	// old picture, so the tile asks again and then loads the new one under a URL of its own.
	let renders = $state(0);
	const src = $derived(renders ? `${preview}&r=${renders}` : preview);
	let seen = untrack(() => preview);
	$effect(() => {
		const url = preview;
		if (url === seen) return;
		seen = url;
		const abort = new AbortController();
		void waitForPreview(url, abort.signal).then((ready) => ready && renders++);
		return () => abort.abort();
	});
	// The preview may not be rendered yet (404); `failed` is per URL so a new version gets a try.
	let failedSrc = $state<string | null>(null);
	const card = $derived(photoCard(photo));
	const selected = $derived(selection?.has(photo.id) ?? false);

	function onkeydown(event: KeyboardEvent) {
		if (selection && pageKey(event) === 'x') {
			selection.toggle(card, order);
			event.preventDefault();
		}
	}
</script>

<li
	class="relative [contain-intrinsic-size:auto_11.25rem] [content-visibility:auto]"
	data-testid="photo-tile"
>
	<a
		href="{resolve('/')}photos/{photo.id}{query}"
		{onkeydown}
		class="grid gap-1 rounded-md focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
	>
		<span
			class="relative block aspect-square overflow-hidden rounded-md bg-muted {selected
				? 'ring-3 ring-primary'
				: ''}"
		>
			{#if src !== failedSrc}
				<img
					{src}
					alt={date ?? m.grid_alt_undated()}
					loading="lazy"
					decoding="async"
					class="size-full object-contain"
					onerror={() => (failedSrc = src)}
				/>
			{:else}
				<span
					class="grid size-full place-items-center p-2 text-center text-xs text-muted-foreground"
				>
					<ImageOffIcon class="size-6" aria-hidden="true" />
					<span class="sr-only">{date ?? m.grid_alt_undated()}</span>
				</span>
			{/if}
			{#if photo.auto_date}
				<span
					class="absolute bottom-1 left-1 rounded bg-background/80 px-1 text-xs"
					title={m.grid_auto_date()}
					data-testid="auto-date-badge"
				>
					<span aria-hidden="true">{m.grid_auto_badge()}</span>
					<span class="sr-only">{m.grid_auto_date()}</span>
				</span>
			{/if}
			{#if photo.has_back}
				<span
					class="absolute right-1 bottom-1 rounded bg-background/80 p-1"
					title={m.grid_has_back()}
				>
					<ScrollTextIcon class="size-4" aria-hidden="true" />
					<span class="sr-only">{m.grid_has_back()}</span>
				</span>
			{/if}
		</span>
		<span aria-hidden="true" class="truncate px-1 text-xs text-muted-foreground">{label}</span>
	</a>
	{#if selection}
		<div class="absolute top-0 left-0 rounded-br-lg bg-background/80 pl-2">
			<SelectBox {selection} {card} {order} label={m.select_photo({ position, label })} compact />
		</div>
	{/if}
</li>
