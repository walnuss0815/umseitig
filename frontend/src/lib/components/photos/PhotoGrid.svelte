<script lang="ts">
	import type { PhotoRef } from '#lib/api/client.js';
	import PhotoTile from '#lib/components/photos/PhotoTile.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { photoCard, type PhotoList } from '#lib/photos/list.svelte.js';
	import { hasFilter, queryString, type PhotoQuery } from '#lib/photos/query.js';
	import type { Selection } from '#lib/selection.svelte.js';

	let {
		list,
		query,
		selection = null,
		empty
	}: {
		list: PhotoList;
		query: PhotoQuery;
		selection?: Selection<PhotoRef> | null;
		// what an empty grid says, when the filters do not explain it
		empty?: string;
	} = $props();

	const cards = $derived(list.items.map(photoCard));
	const link = $derived(queryString(query));

	let sentinel = $state<HTMLElement>();
	// Loads the next page when the end of the grid comes near. Observing again after each page
	// covers a page that does not fill the screen.
	$effect(() => {
		if (!sentinel) return;
		void list.items.length;
		const observer = new IntersectionObserver(
			(entries) => entries.some((entry) => entry.isIntersecting) && void list.loadMore(),
			{ rootMargin: '800px' }
		);
		observer.observe(sentinel);
		return () => observer.disconnect();
	});
</script>

<ul
	aria-label={m.grid_list()}
	class="grid grid-cols-[repeat(auto-fill,minmax(7rem,1fr))] gap-2 sm:grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] sm:gap-3"
>
	{#each list.items as photo, index (photo.id)}
		<PhotoTile {photo} position={index + 1} query={link} {selection} order={cards} />
	{/each}
</ul>
<div bind:this={sentinel} class="h-px"></div>

{#if list.loading}
	<p role="status" class="py-4 text-center text-sm text-muted-foreground">
		{m.photos_loading()}
	</p>
{:else if list.failed}
	<div role="alert" class="grid justify-items-center gap-2 py-4 text-sm text-destructive">
		{m.photos_load_failed()}
		<Button variant="outline" onclick={() => list.retry()}>{m.photos_retry()}</Button>
	</div>
{:else if list.items.length === 0}
	<p class="py-8 text-center text-muted-foreground">
		{empty ?? (hasFilter(query) ? m.photos_none_match() : m.photos_empty())}
	</p>
{/if}
