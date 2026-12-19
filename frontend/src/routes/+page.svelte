<script lang="ts">
	import { goto, invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import type { PhotoRef } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import BulkActions from '#lib/components/photos/BulkActions.svelte';
	import BulkDialog from '#lib/components/photos/BulkDialog.svelte';
	import ConflictDialog from '#lib/components/photos/ConflictDialog.svelte';
	import FilterBar from '#lib/components/photos/FilterBar.svelte';
	import PhotoGrid from '#lib/components/photos/PhotoGrid.svelte';
	import SelectAll from '#lib/components/selection/SelectAll.svelte';
	import SelectionBar from '#lib/components/selection/SelectionBar.svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { PhotoBulk } from '#lib/photos/bulk.svelte.js';
	import type { BulkKind } from '#lib/photos/fields.js';
	import { photoCard, PhotoList } from '#lib/photos/list.svelte.js';
	import { parseQuery, queryString, type PhotoQuery } from '#lib/photos/query.js';
	import { Selection } from '#lib/selection.svelte.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// Viewers browse; selecting and editing is for editors.
	const canEdit = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');

	const list = new PhotoList();
	const selection = new Selection<PhotoRef>();
	const bulk = new PhotoBulk(list, selection, () => void invalidate('app:photo-filters'));

	// The filters are held here and mirrored into the URL, so two quick changes both count; a
	// change of the URL from outside (back, a link) is taken over.
	const fromUrl = () => parseQuery(new URLSearchParams(page.url.search));
	let query = $state<PhotoQuery>(fromUrl());
	$effect(() => {
		const next = fromUrl();
		untrack(() => {
			if (queryString(next) !== queryString(query)) query = next;
		});
	});

	// A new filter starts the list over; the selection belongs to the old one.
	const link = $derived(queryString(query));
	$effect(() => {
		const next = parseQuery(new URLSearchParams(link));
		untrack(() => {
			selection.clear();
			void list.reset(next);
		});
	});
	// Selected photos that are gone from the list are forgotten; the others take their new version.
	$effect(() => {
		const cards = list.items.map(photoCard);
		untrack(() => selection.sync(cards));
	});

	const cards = $derived(list.items.map(photoCard));
	let dialog = $state<BulkKind | null>(null);
	let trashing = $state(false);

	function filter(next: PhotoQuery) {
		query = next;
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- only the query changes
		void goto(`${resolve('/')}${queryString(next)}`, {
			replace: true,
			reset: false
		});
	}

	async function run(set: Parameters<PhotoBulk['run']>[0]) {
		const error = await bulk.run(set);
		if (error) toast.error(error);
	}

	async function trash() {
		trashing = false;
		await run({ trash: true });
	}
</script>

<div class="grid gap-4 p-4">
	<h1 class="text-xl font-semibold">{m.photos_title()}</h1>
	<FilterBar {query} albums={data.albums} tags={data.tags} onchange={filter} />
	{#if canEdit && cards.length > 0}
		<SelectAll {selection} {cards} label={m.select_all_loaded({ count: cards.length })} />
	{/if}
	<PhotoGrid {list} {query} selection={canEdit ? selection : null} />
	{#if canEdit}
		<SelectionBar count={selection.count} busy={bulk.busy} onclear={() => selection.clear()}>
			{#snippet actions(disabled: boolean)}
				<BulkActions
					{disabled}
					onopen={(kind: BulkKind) => (dialog = kind)}
					onrotate={(degrees: 90 | 180 | 270) => run({ rotation_delta: degrees })}
					ontrash={() => (trashing = true)}
				/>
			{/snippet}
		</SelectionBar>
	{/if}
</div>

{#if dialog}
	<BulkDialog
		kind={dialog}
		count={selection.count}
		{bulk}
		albums={data.albums}
		tags={data.tags}
		albumId={query.album_id}
		onclose={() => (dialog = null)}
	/>
{/if}

<ConfirmDialog
	open={trashing}
	title={m.bulk_trash_title({ count: selection.count })}
	description={m.bulk_trash_text()}
	confirm={m.bulk_trash()}
	destructive
	onconfirm={trash}
	oncancel={() => (trashing = false)}
/>
<ConflictDialog {bulk} {list} />
