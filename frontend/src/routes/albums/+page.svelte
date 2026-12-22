<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { resolve } from '$app/paths';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import { countsText } from '#lib/albums/form.js';
	import AlbumCover from '#lib/components/albums/AlbumCover.svelte';
	import AlbumCreateDialog from '#lib/components/albums/AlbumCreateDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const canEdit = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');
	let creating = $state(false);
</script>

<div class="grid gap-4 p-4">
	<div class="flex flex-wrap items-center justify-between gap-2">
		<PageTitle title={m.albums_title()} />
		<h1 class="text-xl font-semibold">{m.albums_title()}</h1>
		{#if canEdit}
			<div class="flex flex-wrap gap-2">
				<Button variant="outline" href={resolve('/tags')}>{m.tags_title()}</Button>
				<Button onclick={() => (creating = true)}>
					<PlusIcon aria-hidden="true" />
					{m.album_create()}
				</Button>
			</div>
		{/if}
	</div>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.albums_load_failed()}</p>
	{:else if data.albums.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.albums_empty()}</p>
	{:else}
		<ul
			aria-label={m.albums_title()}
			class="grid grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] gap-3 sm:grid-cols-[repeat(auto-fill,minmax(14rem,1fr))] sm:gap-4"
		>
			{#each data.albums as album (album.id)}
				<li data-testid="album-card">
					<a
						href={resolve('/albums/[id]', { id: album.id })}
						class="grid gap-2 rounded-lg focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
					>
						<AlbumCover cover={album.cover} alt="" />
						<span class="grid gap-0.5 px-1">
							<span class="font-medium break-words">{album.name}</span>
							<span class="text-sm text-muted-foreground">
								{album.period_text ?? m.album_no_period()}
							</span>
							<span class="text-sm text-muted-foreground">
								{countsText(album.photo_count, album.dated_count, album.reviewed_count)}
							</span>
						</span>
					</a>
				</li>
			{/each}
		</ul>
	{/if}
</div>

{#if creating}
	<AlbumCreateDialog onclose={() => (creating = false)} />
{/if}
