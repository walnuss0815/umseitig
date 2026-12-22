<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import { api, type KeptChange } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import SelectAll from '#lib/components/selection/SelectAll.svelte';
	import SelectionBar from '#lib/components/selection/SelectionBar.svelte';
	import TrashTile from '#lib/components/trash/TrashTile.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { refreshOpenCount } from '#lib/duplicates/count.svelte.js';
	import { blockingIds } from '#lib/duplicates/merge.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { trashDeleteTitle } from '#lib/plurals.js';
	import { Selection } from '#lib/selection.svelte.js';
	import {
		daysLeftText,
		keptTexts,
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

	// what a restore left on the photos that merges went into, and the photos a restore waits for
	let kept = $state<KeptChange[]>([]);
	let blocking = $state<string[]>([]);
	const merged = $derived(photos.some((photo) => photo.merged_into));
	// deleting a keeper takes the back of a merged photo with it, if that is still on the keeper
	const holdsBack = $derived(
		selection.items.some(
			(item) =>
				item.kind === 'photo' &&
				photos.find((photo) => photo.photo_id === item.id)?.merged_back_pending.length
		)
	);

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
		kept = [];
		blocking = [];
		try {
			const {
				data: result,
				error,
				response
			} = await api.POST(path, {
				body: trashRequest(selection.items)
			});
			if (response.ok) {
				toast.success(done(count));
				kept = result?.kept_changes ?? [];
				// a restore may undo a merge, which opens the pair again
				if (path === '/trash/restore') void refreshOpenCount(true);
				selection.clear();
				if (!deleting) heading?.focus();
			} else {
				toast.error(errorText(error, response));
				if (response.status === 409) blocking = blockingIds(error);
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

	function selectBlocking() {
		selection.set(photos.filter((photo) => blocking.includes(photo.photo_id)).map(photoCard), true);
		blocking = [];
	}

	// The Delete button is gone once everything selected was deleted: the heading gets focus.
	function afterClose(event: Event) {
		if (selection.count > 0) return;
		event.preventDefault();
		heading?.focus();
	}
</script>

<div class="grid gap-4 p-4">
	<PageTitle title={m.trash_title()} />
	<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">{m.trash_title()}</h1>
	<p class="text-sm text-muted-foreground">{m.trash_intro()}</p>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.trash_load_failed()}</p>
	{:else if cards.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.trash_empty()}</p>
	{:else}
		<SelectAll {selection} {cards} label={m.trash_select_all({ count: cards.length })} />

		{#if blocking.length > 0}
			<div
				role="alert"
				class="grid gap-2 rounded-lg border border-amber-500 p-3 text-sm"
				data-testid="trash-blocking"
			>
				<p>{m.trash_merged_since()}</p>
				<div>
					<Button variant="outline" onclick={selectBlocking}>
						{m.trash_merged_since_select()}
					</Button>
				</div>
			</div>
		{/if}
		{#if kept.length > 0}
			<ul class="grid gap-2" role="status" data-testid="trash-kept">
				{#each kept as change (change.photo_id)}
					<li class="rounded-lg border p-3 text-sm">
						{#each keptTexts(change.fields) as text (text)}
							<span class="block">{text}</span>
						{/each}
						<a
							href={resolve('/photos/[id]', { id: change.photo_id })}
							class="rounded-sm underline focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
						>
							{m.trash_kept_changes_open()}
						</a>
					</li>
				{/each}
			</ul>
		{/if}

		{#if photos.length > 0}
			<section class="grid gap-2" aria-labelledby="trash-photos">
				<h2 id="trash-photos" class="text-lg font-semibold">{m.trash_photos()}</h2>
				{#if merged}
					<p class="text-sm text-muted-foreground" data-testid="trash-merged-note">
						{m.trash_merged_note()}
					</p>
				{/if}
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
							mergedInto={photo.merged_into}
							mergedLink={!photos.some((other) => other.photo_id === photo.merged_into)}
							restoreFirst={blocking.includes(photo.photo_id)}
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
	description={holdsBack
		? `${m.trash_delete_text()} ${m.trash_delete_merged_back()}`
		: m.trash_delete_text()}
	confirm={m.trash_delete()}
	destructive
	onconfirm={purge}
	oncancel={() => (deleting = false)}
	oncloseautofocus={afterClose}
/>
