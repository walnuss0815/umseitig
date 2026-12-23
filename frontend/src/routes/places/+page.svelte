<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import PencilIcon from '@lucide/svelte/icons/pencil';
	import PlusIcon from '@lucide/svelte/icons/plus';
	import Trash2Icon from '@lucide/svelte/icons/trash-2';
	import { toast } from 'svelte-sonner';
	import {
		api,
		type AlbumRef,
		type CustomPlaceOut,
		type CustomPlaceSaved,
		type OldPlace
	} from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import CustomPlaceDialog from '#lib/components/places/CustomPlaceDialog.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Table from '#lib/components/ui/table/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const editor = $derived(data.user?.role === 'admin' || data.user?.role === 'editor');
	const osm = (p: { latitude: number; longitude: number }) =>
		`https://www.openstreetmap.org/?mlat=${p.latitude}&mlon=${p.longitude}#map=15/${p.latitude}/${p.longitude}`;

	let dialog = $state(false);
	let editing = $state<CustomPlaceOut | undefined>();
	let deleting = $state<CustomPlaceOut | null>(null);
	// a saved place that moved or was renamed: what the photos that use it are asked about
	let asking = $state<{ place: CustomPlaceOut; old: OldPlace; count: number } | null>(null);
	let albums = $state<AlbumRef[]>([]);
	let working = false;

	function add() {
		editing = undefined;
		dialog = true;
	}

	function edit(place: CustomPlaceOut) {
		editing = place;
		dialog = true;
	}

	async function saved(result: CustomPlaceSaved | CustomPlaceOut, old?: OldPlace) {
		await invalidate('app:places');
		albums = 'albums' in result ? result.albums : [];
		if ('albums' in result && old && result.photo_count > 0)
			asking = { place: result.place, old, count: result.photo_count };
	}

	// Rounds of at most 1000 photos until none is left; every round is one batch that can be undone.
	async function apply({ place, old }: NonNullable<typeof asking>) {
		if (working) return;
		working = true;
		asking = null;
		const batches: string[] = [];
		let changed = 0;
		try {
			for (;;) {
				const {
					data: round,
					error,
					response
				} = await api.POST('/custom-places/{place_id}/apply', {
					params: { path: { place_id: place.id } },
					body: { old }
				});
				if (!round) {
					const conflict =
						(error as { detail?: unknown } | undefined)?.detail === 'version_conflict';
					toast.error(conflict ? m.places_photos_changed() : errorText(error, response));
					break;
				}
				if (round.batch_id) batches.push(round.batch_id);
				changed += round.changed;
				albums = round.albums;
				// photos that stay (locked by someone else) would repeat the round for ever
				if (round.remaining === 0 || round.changed === 0) break;
			}
		} catch {
			toast.error(m.error_unknown());
		}
		working = false;
		if (changed > 0)
			toast.success(changed === 1 ? m.places_updated_one() : m.places_updated({ count: changed }), {
				duration: 15_000,
				action: { label: m.photopage_undo(), onClick: () => void undo(batches) }
			});
	}

	// newest batch first
	async function undo(batches: string[]) {
		try {
			for (const batch_id of [...batches].reverse()) {
				const { error, response } = await api.POST('/changes/{batch_id}/undo', {
					params: { path: { batch_id } }
				});
				if (!response.ok) return toast.error(errorText(error, response));
			}
			toast.success(m.photopage_undone());
		} catch {
			toast.error(m.error_unknown());
		}
	}

	async function remove(place: CustomPlaceOut) {
		try {
			const { error, response } = await api.DELETE('/custom-places/{place_id}', {
				params: { path: { place_id: place.id } }
			});
			if (!response.ok) toast.error(errorText(error, response));
			else toast.success(m.places_deleted({ name: place.name }));
		} catch {
			toast.error(m.error_unknown());
		}
		deleting = null;
		await invalidate('app:places');
	}
</script>

<div class="grid gap-4 p-4">
	<div class="flex flex-wrap items-center justify-between gap-2">
		<PageTitle title={m.places_title()} />
		<h1 class="text-xl font-semibold">{m.places_title()}</h1>
		{#if editor}
			<Button onclick={add}><PlusIcon aria-hidden="true" />{m.places_new()}</Button>
		{/if}
	</div>
	<p class="text-sm text-muted-foreground">{m.places_intro()}</p>

	{#if albums.length > 0}
		<div role="status" class="grid gap-1 rounded-lg border p-3 text-sm">
			<p>{m.places_albums_by_hand()}</p>
			<ul class="list-disc pl-5">
				{#each albums as album (album.id)}
					<li>
						<a
							href={resolve('/albums/[id]', { id: album.id })}
							class="underline underline-offset-4"
						>
							{album.name}
						</a>
					</li>
				{/each}
			</ul>
		</div>
	{/if}

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.places_load_failed()}</p>
	{:else if data.places.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.places_empty()}</p>
	{:else}
		<Table.Root>
			<Table.Header>
				<Table.Row>
					<Table.Head>{m.places_col_name()}</Table.Head>
					<Table.Head>{m.places_col_aliases()}</Table.Head>
					<Table.Head>{m.places_col_coordinates()}</Table.Head>
					{#if editor}
						<Table.Head><span class="sr-only">{m.places_edit()}</span></Table.Head>
					{/if}
				</Table.Row>
			</Table.Header>
			<Table.Body>
				{#each data.places as place (place.id)}
					<Table.Row>
						<Table.Cell class="font-medium break-words whitespace-normal">{place.name}</Table.Cell>
						<Table.Cell class="break-words whitespace-normal">
							{place.aliases.join(', ')}
						</Table.Cell>
						<Table.Cell class="whitespace-normal">
							{place.latitude}, {place.longitude}
							<!-- eslint-disable svelte/no-navigation-without-resolve -- an address outside the app -->
							<a
								href={osm(place)}
								target="_blank"
								rel="noopener noreferrer"
								class="ml-1 underline underline-offset-4"
								aria-label="{m.places_osm()}: {place.name}"
							>
								{m.places_osm()}
							</a>
							<!-- eslint-enable svelte/no-navigation-without-resolve -->
						</Table.Cell>
						{#if editor}
							<Table.Cell class="text-right whitespace-nowrap">
								<Button
									variant="ghost"
									size="icon"
									aria-label="{m.places_edit()}: {place.name}"
									onclick={() => edit(place)}
								>
									<PencilIcon aria-hidden="true" />
								</Button>
								<Button
									variant="ghost"
									size="icon"
									aria-label="{m.places_delete()}: {place.name}"
									onclick={() => (deleting = place)}
								>
									<Trash2Icon aria-hidden="true" />
								</Button>
							</Table.Cell>
						{/if}
					</Table.Row>
				{/each}
			</Table.Body>
		</Table.Root>
	{/if}
</div>

{#if editor}
	<CustomPlaceDialog bind:open={dialog} place={editing} onsaved={saved} />

	<ConfirmDialog
		open={asking !== null}
		title={m.places_update_title()}
		description={asking?.count === 1
			? m.places_update_photos_one()
			: m.places_update_photos({ count: asking?.count ?? 0 })}
		confirm={m.places_update_confirm()}
		focusConfirm
		onconfirm={() => asking && void apply(asking)}
		oncancel={() => (asking = null)}
	/>

	<ConfirmDialog
		open={deleting !== null}
		title={m.places_delete_title({ name: deleting?.name ?? '' })}
		description={m.places_delete_text()}
		confirm={m.places_delete()}
		destructive
		onconfirm={() => deleting && void remove(deleting)}
		oncancel={() => (deleting = null)}
	/>
{/if}
