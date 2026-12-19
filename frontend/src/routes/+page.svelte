<script lang="ts">
	import { goto, invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { untrack } from 'svelte';
	import FilterBar from '#lib/components/photos/FilterBar.svelte';
	import PhotoBrowser from '#lib/components/photos/PhotoBrowser.svelte';
	import { m } from '#lib/paraglide/messages.js';
	import { parseQuery, queryString, type PhotoQuery } from '#lib/photos/query.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// Viewers browse; selecting and editing is for editors.
	const canEdit = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');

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
	<h1 class="text-xl font-semibold">{m.photos_title()}</h1>
	<FilterBar {query} albums={data.albums} tags={data.tags} onchange={filter} />
	<PhotoBrowser
		{query}
		albums={data.albums}
		tags={data.tags}
		{canEdit}
		onsaved={() => void invalidate('app:photo-filters')}
	/>
</div>
