<script lang="ts">
	import { invalidate } from '$app/navigation';
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import { api } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import SelectAll from '#lib/components/selection/SelectAll.svelte';
	import SelectionBar from '#lib/components/selection/SelectionBar.svelte';
	import TrashTile from '#lib/components/trash/TrashTile.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { trashDeleteTitle } from '#lib/plurals.js';
	import { Selection } from '#lib/selection.svelte.js';
	import {
		daysLeftText,
		photoCard,
		sideCard,
		trashRequest,
		type TrashRef
	} from '#lib/trash/cards.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	const isAdmin = $derived(data.user?.role === 'admin');
	const photos = $derived(data.trash.photos);
	const sides = $derived(data.trash.sides);
	const cards = $derived([...photos.map(photoCard), ...sides.map(sideCard)]);

	const selection = new Selection<TrashRef>();
	// What is gone from the trash (restored, purged, by someone else) leaves the selection.
	$effect(() => {
		const now = cards;
		untrack(() => selection.sync(now));
	});

	let busy = $state(false);
	let deleting = $state(false);
	// takes focus when the buttons of the selection bar are gone
	let heading = $state<HTMLElement>();

	const day = (at: string) =>
		new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium' }).format(new Date(at));

	async function run(path: '/trash/restore' | '/trash/delete', done: (count: number) => string) {
		if (busy) return;
		busy = true;
		const count = selection.count;
		try {
			const { error, response } = await api.POST(path, { body: trashRequest(selection.items) });
			if (response.ok) {
				toast.success(done(count));
				selection.clear();
				if (!deleting) heading?.focus();
			} else {
				toast.error(errorText(error, response));
			}
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
		}
		// after a refusal too: the trash may have changed under us
		await invalidate('app:trash');
	}

	async function purge() {
		await run('/trash/delete', (count) => m.trash_deleted({ count }));
		deleting = false;
	}

	// The Delete button is gone once everything selected was deleted: the heading gets focus.
	function afterClose(event: Event) {
		if (selection.count > 0) return;
		event.preventDefault();
		heading?.focus();
	}
</script>

<div class="grid gap-4 p-4">
	<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">{m.trash_title()}</h1>
	<p class="text-sm text-muted-foreground">{m.trash_intro()}</p>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.trash_load_failed()}</p>
	{:else if cards.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.trash_empty()}</p>
	{:else}
		<SelectAll {selection} {cards} label={m.trash_select_all({ count: cards.length })} />

		{#if photos.length > 0}
			<section class="grid gap-2" aria-labelledby="trash-photos">
				<h2 id="trash-photos" class="text-lg font-semibold">{m.trash_photos()}</h2>
				<ul
					class="grid grid-cols-[repeat(auto-fill,minmax(7rem,1fr))] gap-2 sm:grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] sm:gap-3"
				>
					{#each photos as photo, index (photo.photo_id)}
						<TrashTile
							position={index + 1}
							sideId={photo.side_id}
							editVersion={photo.edit_version}
							label={m.trash_photo_label({ date: day(photo.deleted_at) })}
							days={daysLeftText(photo.days_left)}
							{selection}
							card={photoCard(photo)}
							order={cards}
						/>
					{/each}
				</ul>
			</section>
		{/if}

		{#if sides.length > 0}
			<section class="grid gap-2" aria-labelledby="trash-sides">
				<h2 id="trash-sides" class="text-lg font-semibold">{m.trash_sides()}</h2>
				<p class="text-sm text-muted-foreground">{m.trash_sides_note()}</p>
				<p class="text-sm text-muted-foreground">{m.trash_sides_note_closed()}</p>
				<ul
					class="grid grid-cols-[repeat(auto-fill,minmax(7rem,1fr))] gap-2 sm:grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] sm:gap-3"
				>
					{#each sides as side, index (side.side_id)}
						<TrashTile
							position={index + 1}
							sideId={side.side_id}
							editVersion={side.edit_version}
							label={m.trash_side_label({ date: day(side.discarded_at) })}
							days={daysLeftText(side.days_left)}
							{selection}
							card={sideCard(side)}
							order={cards}
						/>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}

	<SelectionBar count={selection.count} {busy} onclear={() => selection.clear()}>
		{#snippet actions(disabled: boolean)}
			<Button
				variant="outline"
				class="px-3"
				{disabled}
				onclick={() => run('/trash/restore', (count) => m.trash_restored({ count }))}
			>
				{m.trash_restore()}
			</Button>
			{#if isAdmin}
				<Button variant="destructive" class="px-3" {disabled} onclick={() => (deleting = true)}>
					{m.trash_delete()}
				</Button>
			{/if}
		{/snippet}
	</SelectionBar>
</div>

<ConfirmDialog
	open={deleting}
	title={trashDeleteTitle(selection.count)}
	description={m.trash_delete_text()}
	confirm={m.trash_delete()}
	destructive
	onconfirm={purge}
	oncancel={() => (deleting = false)}
	oncloseautofocus={afterClose}
/>
