<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { goto, invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { toast } from 'svelte-sonner';
	import { api, type AlbumDetail } from '#lib/api/client.js';
	import { countsText, coverKind, periodText } from '#lib/albums/form.js';
	import AlbumCover from '#lib/components/albums/AlbumCover.svelte';
	import AlbumEditor from '#lib/components/albums/AlbumEditor.svelte';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import AiActions from '#lib/components/review/AiActions.svelte';
	import PeriodApply from '#lib/components/review/PeriodApply.svelte';
	import PhotoBrowser from '#lib/components/photos/PhotoBrowser.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { albumDeleteText } from '#lib/plurals.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const canEdit = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');
	let editor = $state<{ setCover: (side: string | null) => Promise<void>; discard: () => void }>();
	let editing = $state(false);
	let deleting = $state(false);
	let heading = $state<HTMLElement>();

	const COVERS = {
		auto: m.album_cover_auto,
		envelope: m.album_cover_envelope,
		photo: m.album_cover_photo
	};

	const refresh = () => void invalidate('app:album');

	async function remove(album: AlbumDetail) {
		deleting = false;
		try {
			const { error, response } = await api.DELETE('/albums/{album_id}', {
				params: { path: { album_id: album.id } }
			});
			if (!response.ok) {
				toast.error(errorText(error, response));
				return;
			}
			toast.success(m.album_deleted({ name: album.name }));
			editor?.discard();
			await goto(resolve('/albums'));
		} catch {
			toast.error(m.error_unknown());
		}
	}
</script>

<div class="grid gap-4 p-4">
	<p class="text-sm text-muted-foreground">
		<a href={resolve('/albums')} class="underline-offset-4 hover:underline">{m.albums_title()}</a>
	</p>

	{#if !data.album}
		<p role="alert" class="py-8 text-center text-muted-foreground">
			{data.missing ? m.album_missing() : m.albums_load_failed()}
		</p>
	{:else}
		{@const album = data.album}
		{@const kind = coverKind(album.cover_side_id, album)}
		<header class="grid gap-4 sm:grid-cols-[14rem_1fr]">
			<AlbumCover cover={album.cover} alt={m.album_cover_alt({ name: album.name })} />
			<div class="grid content-start gap-2">
				<PageTitle title={album.name} />
				<h1 class="text-xl font-semibold break-words">{album.name}</h1>
				<p class="text-sm text-muted-foreground">
					{countsText(album.photo_count, album.dated_count, album.reviewed_count)}
				</p>
				{#if album.period_text}
					<p class="text-sm" data-testid="album-period">
						{album.period_text}
						{#if album.period_start}
							<span class="text-muted-foreground">
								({periodText(album.period_start, album.period_end)})
							</span>
						{/if}
					</p>
				{/if}
				{#if album.place_name}
					<p class="text-sm">{album.place_name}</p>
				{/if}
				{#if album.description}
					<p class="text-sm whitespace-pre-line">{album.description}</p>
				{/if}
				{#if !canEdit && album.notes}
					<p class="text-sm whitespace-pre-line text-muted-foreground">{album.notes}</p>
				{/if}
				{#if canEdit}
					<div class="flex flex-wrap gap-2">
						<Button
							variant="outline"
							aria-expanded={editing}
							aria-controls="album-edit"
							onclick={() => (editing = !editing)}
						>
							{m.album_edit()}
						</Button>
						<Button variant="outline" onclick={() => (deleting = true)}>
							{m.album_delete()}
						</Button>
					</div>
					<AiActions albumId={album.id} onchanged={refresh} />
					{#if album.period_text}
						<div>
							<PeriodApply
								albumId={album.id}
								version={album.version}
								period={album.period_text}
								onchanged={refresh}
							/>
						</div>
					{/if}
				{/if}
			</div>
		</header>

		{#if canEdit}
			<div id="album-edit" hidden={!editing} class="grid gap-4 lg:grid-cols-2">
				{#key album.id}
					<Card.Root>
						<Card.Header><Card.Title><h2>{m.album_edit()}</h2></Card.Title></Card.Header>
						<Card.Content>
							<AlbumEditor bind:this={editor} {album} onsaved={refresh} />
						</Card.Content>
					</Card.Root>
				{/key}
				<Card.Root>
					<Card.Header><Card.Title><h2>{m.album_cover()}</h2></Card.Title></Card.Header>
					<Card.Content class="grid gap-3">
						<p role="status" class="text-sm font-medium" data-testid="cover-now">
							{m.album_cover_now({ kind: COVERS[kind]() })}
						</p>
						<p class="text-sm text-muted-foreground">{m.album_cover_text()}</p>
						<div class="flex flex-wrap gap-2">
							<Button
								variant="outline"
								aria-pressed={kind === 'auto'}
								onclick={() => kind !== 'auto' && editor?.setCover(null)}
							>
								{m.album_cover_auto()}
							</Button>
							{#if album.envelope_side_id}
								<Button
									variant="outline"
									aria-pressed={kind === 'envelope'}
									onclick={() => kind !== 'envelope' && editor?.setCover(album.envelope_side_id)}
								>
									{m.album_cover_envelope()}
								</Button>
							{/if}
						</div>
					</Card.Content>
				</Card.Root>
			</div>
		{/if}

		<h2 bind:this={heading} tabindex="-1" class="text-lg font-semibold">{m.photos_title()}</h2>
		<PhotoBrowser
			{heading}
			query={{ album_id: album.id }}
			albums={data.albums}
			tags={data.tags}
			{canEdit}
			isAdmin={data.user?.role === 'admin'}
			albumName={album.name}
			inAlbum
			onsaved={refresh}
			oncover={(side: string) => void editor?.setCover(side)}
		/>

		<ConfirmDialog
			open={deleting}
			title={m.album_delete_title({ name: album.name })}
			description={albumDeleteText(album.photo_count, album.envelope_side_id !== null)}
			confirm={m.album_delete()}
			destructive
			onconfirm={() => remove(album)}
			oncancel={() => (deleting = false)}
		/>
	{/if}
</div>
