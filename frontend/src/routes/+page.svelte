<script lang="ts" module>
	import { PhotoList } from '#lib/photos/list.svelte.js';

	// Kept across visits: coming back from a photo shows the grid where it was left, with the
	// scroll position, and brings it up to date.
	const list = new PhotoList();
	let owner: string | undefined;
</script>

<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { goto, invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { untrack } from 'svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import FilterBar from '#lib/components/photos/FilterBar.svelte';
	import PhotoBrowser from '#lib/components/photos/PhotoBrowser.svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { parseQuery, queryString, type PhotoQuery } from '#lib/photos/query.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// Viewers browse; selecting and editing is for editors.
	const canEdit = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');

	// Another user must not see the tiles of the one before.
	untrack(() => {
		if (owner !== data.user?.id) list.clear();
		owner = data.user?.id;
	});

	let heading = $state<HTMLElement>();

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

	function filter(next: PhotoQuery) {
		query = next;
		// eslint-disable-next-line svelte/no-navigation-without-resolve -- only the query changes
		void goto(`${resolve('/')}${queryString(next)}`, {
			replace: true,
			reset: false
		});
	}
</script>

<div class="grid gap-4 p-4">
	<PageTitle title={m.photos_title()} />
	<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">{m.photos_title()}</h1>
	<FilterBar {query} albums={data.albums} tags={data.tags} editor={canEdit} onchange={filter} />
	{#if canEdit && query.open_suggestions}
		<div>
			<Button
				variant="outline"
				href={`${resolve('/review')}${query.album_id ? `?album=${query.album_id}` : ''}`}
				data-testid="start-review"
			>
				{m.review_start()}
			</Button>
		</div>
	{/if}
	<PhotoBrowser
		{list}
		{heading}
		{query}
		albums={data.albums}
		tags={data.tags}
		{canEdit}
		isAdmin={data.user?.role === 'admin'}
		onsaved={() => void invalidate('app:photo-filters')}
	/>
</div>
