<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import type { AlbumOut, PhotoRef, TagOut } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import BulkActions from '#lib/components/photos/BulkActions.svelte';
	import BulkDialog from '#lib/components/photos/BulkDialog.svelte';
	import ConflictDialog from '#lib/components/photos/ConflictDialog.svelte';
	import PhotoGrid from '#lib/components/photos/PhotoGrid.svelte';
	import SelectAll from '#lib/components/selection/SelectAll.svelte';
	import SelectionBar from '#lib/components/selection/SelectionBar.svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { PhotoBulk } from '#lib/photos/bulk.svelte.js';
	import type { BulkKind } from '#lib/photos/fields.js';
	import { photoCard, PhotoList } from '#lib/photos/list.svelte.js';
	import { parseQuery, queryString, type PhotoQuery } from '#lib/photos/query.js';
	import { Selection } from '#lib/selection.svelte.js';

	// The photo grid with selection and bulk actions, for the photo page and the album page. The
	// grid starts over when `query` changes.
	let {
		query,
		albums,
		tags,
		canEdit,
		onsaved = () => {},
		inAlbum = false,
		oncover
	}: {
		query: PhotoQuery;
		albums: AlbumOut[];
		tags: TagOut[];
		// viewers browse; selecting and editing is for editors
		canEdit: boolean;
		// after a bulk edit went through (albums and tags may have changed)
		onsaved?: () => void;
		// the query's album is the page's own: its photos can be removed from it, one can be its cover
		inAlbum?: boolean;
		oncover?: (frontSideId: string) => void;
	} = $props();

	const list = new PhotoList();
	const selection = new Selection<PhotoRef>();
	const bulk = new PhotoBulk(list, selection, () => onsaved());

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

	async function run(set: Parameters<PhotoBulk['run']>[0]) {
		const error = await bulk.run(set);
		if (error) toast.error(error);
	}

	async function trash() {
		trashing = false;
		await run({ trash: true });
	}

	const cover = $derived(
		oncover && selection.count === 1
			? () => {
					const photo = list.items.find((item) => item.id === selection.first);
					if (photo) oncover(photo.front_side_id);
				}
			: undefined
	);
</script>

{#if canEdit && cards.length > 0}
	<SelectAll {selection} {cards} label={m.select_all_loaded({ count: cards.length })} />
{/if}
<PhotoGrid
	{list}
	{query}
	selection={canEdit ? selection : null}
	empty={inAlbum ? m.album_empty() : undefined}
/>
{#if canEdit}
	<SelectionBar count={selection.count} busy={bulk.busy} onclear={() => selection.clear()}>
		{#snippet actions(disabled: boolean)}
			<BulkActions
				{disabled}
				onopen={(kind: BulkKind) => (dialog = kind)}
				onrotate={(degrees: 90 | 180 | 270) => run({ rotation_delta: degrees })}
				ontrash={() => (trashing = true)}
				onremove={inAlbum && query.album_id
					? () => run({ remove_album: query.album_id })
					: undefined}
				oncover={cover}
			/>
		{/snippet}
	</SelectionBar>
{/if}

{#if dialog}
	<BulkDialog
		kind={dialog}
		count={selection.count}
		{bulk}
		{albums}
		{tags}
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
