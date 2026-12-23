<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { onDestroy, tick, untrack } from 'svelte';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import KeyboardIcon from '@lucide/svelte/icons/keyboard';
	import { api } from '#lib/api/client.js';
	import ConflictDialog from '#lib/components/ConflictDialog.svelte';
	import SideImage from '#lib/components/photo/SideImage.svelte';
	import KeyHelp from '#lib/components/review/KeyHelp.svelte';
	import PeriodApply from '#lib/components/review/PeriodApply.svelte';
	import SuggestionRow from '#lib/components/review/SuggestionRow.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { offerAlias } from '#lib/places/alias.js';
	import { fieldLabel } from '#lib/review/format.js';
	import { keyInput, reviewAction } from '#lib/review/keys.js';
	import { refreshReviewCount } from '#lib/review/count.svelte.js';
	import { ALBUM } from '#lib/review/queue.js';
	import { ReviewSession } from '#lib/review/session.svelte.js';
	import { swipe } from '#lib/review/swipe.js';
	import { numberOf, sidesOf } from '#lib/suggestions/numbers.js';

	let { albumId }: { albumId: string | null } = $props();

	const session = new ReviewSession();
	type Row = { accept: () => void; ignore: () => void; edit: () => Promise<void> };
	let rows = $state<Record<string, Row | undefined>>({});
	let heading = $state<HTMLElement>();
	let list = $state<HTMLElement>();
	let helping = $state(false);
	// the row the keys 'E' act on: the one the focus is in, else the first
	let focused = $state(0);
	// reading jobs still waiting: more suggestions may come
	let working = $state(0);

	untrack(() => void session.load(albumId));
	onDestroy(() => session.destroy());
	void api
		.GET('/ai/status')
		.then(({ data }) => {
			const queue = (data as { queue?: Record<string, number> } | undefined)?.queue;
			working = (queue?.queued ?? 0) + (queue?.running ?? 0);
		})
		.catch(() => {});

	const entry = $derived(session.entry);
	const photo = $derived(session.photo);
	const album = $derived(session.album);
	const sides = $derived(sidesOf(photo));
	// at most one open suggestion per type (and side): a digit without a row finds nothing
	const byNumber = $derived(new Map(session.open.map((s) => [numberOf(s, sides), s.id])));
	const rowOf = (id: string | undefined) => (id === undefined ? undefined : rows[id]);
	const isAlbum = $derived(entry?.key === ALBUM);
	// A typed date is read against the album the backend uses: where the photo was imported, else
	// the only album it is in.
	const dateAlbum = $derived(
		photo?.origin_album_id ?? (photo?.albums.length === 1 ? photo.albums[0].id : null)
	);
	const back = $derived(
		albumId ? resolve('/albums/[id]', { id: albumId }) : `${resolve('/')}?open_suggestions=1`
	);

	// leaving the review shows the new number at once
	$effect(() => () => void refreshReviewCount(true));
	// Focus goes to the heading of the photo when it changes, and when a decision removed the
	// button that had it.
	$effect(() => {
		void session.index;
		void session.open.map((s) => s.id).join();
		void tick().then(() => {
			const active = document.activeElement;
			if (!active || active === document.body) heading?.focus({ preventScroll: true });
		});
	});
	$effect(() => {
		void entry?.key;
		untrack(() => {
			focused = 0;
			heading?.focus({ preventScroll: true });
			window.scrollTo({ top: 0 });
			list?.scrollTo({ top: 0 });
		});
	});

	function onkeydown(event: KeyboardEvent) {
		if (event.defaultPrevented || helping || session.conflict) return;
		const target = event.target as Element | null;
		// a dialog (the zoomed image) has its own keys
		if (target?.closest?.('[role="dialog"]')) return;
		const action = reviewAction(keyInput(event));
		if (!action) return;
		event.preventDefault();
		switch (action.type) {
			case 'accept_all':
				void session.acceptAll();
				break;
			case 'ignore_all':
				void session.ignoreAll();
				break;
			case 'accept':
				rowOf(byNumber.get(action.n))?.accept();
				break;
			case 'ignore':
				rowOf(byNumber.get(action.n))?.ignore();
				break;
			case 'edit':
				void rowOf(session.open[Math.min(focused, session.open.length - 1)]?.id)?.edit();
				break;
			case 'next':
				void session.next();
				break;
			case 'previous':
				void session.previous();
				break;
			case 'leave':
				// eslint-disable-next-line svelte/no-navigation-without-resolve -- `back` is resolved above
				void goto(back);
				break;
			case 'help':
				helping = true;
				break;
		}
	}

	const conflictRows = $derived(
		session.conflict
			? [
					{
						key: session.conflict.suggestion.field,
						label: fieldLabel(session.conflict.suggestion.field),
						mine: session.conflict.mine,
						theirs: session.conflict.theirs
					}
				]
			: null
	);
</script>

<svelte:window {onkeydown} />

<div
	class="mx-auto grid max-w-6xl gap-4 p-4 desk:h-[calc(100dvh-3.5rem)] desk:grid-rows-[auto_minmax(0,1fr)]"
	data-testid="review"
	aria-busy={session.busy}
>
	<PageTitle title={m.review_title()} />
	<div class="flex flex-wrap items-center gap-x-4 gap-y-1">
		<!-- eslint-disable-next-line svelte/no-navigation-without-resolve -- `back` is resolved above -->
		<a href={back} class="text-sm text-muted-foreground underline-offset-4 hover:underline">
			{album ? album.name : m.photos_title()}
		</a>
		<h1 class="text-xl font-semibold">{m.review_title()}</h1>
		{#if entry}
			<h2
				bind:this={heading}
				tabindex="-1"
				class="font-medium outline-none"
				data-testid="review-position"
			>
				{isAlbum
					? m.review_album_entry()
					: m.review_position({ at: session.index + 1, total: session.entries.length })}
			</h2>
		{/if}
		{#if session.entries.length > 0}
			<p class="text-sm" data-testid="review-progress">
				{m.review_progress({ done: session.reviewed, total: session.entries.length })}
			</p>
		{/if}
		{#if session.missing}
			<p role="status" class="text-sm text-destructive" data-testid="review-missing">
				{m.review_pages_missing()}
				<Button
					variant="link"
					class="px-1"
					onclick={() => void session.retry()}
					data-testid="review-missing-retry"
				>
					{m.photos_retry()}
				</Button>
			</p>
		{/if}
		<Button
			variant="outline"
			class="ml-auto"
			onclick={() => (helping = true)}
			data-testid="show-keys"
		>
			<KeyboardIcon aria-hidden="true" />
			{m.keys_show()}
		</Button>
	</div>

	{#if session.loading}
		<p class="py-8 text-center text-muted-foreground">{m.review_loading()}</p>
	{:else if session.failed}
		<div class="grid justify-items-center gap-2 py-8">
			<p role="alert" class="text-destructive">{m.review_load_failed()}</p>
			<Button variant="outline" onclick={() => void session.load(albumId)}>
				{m.photos_retry()}
			</Button>
		</div>
	{:else if session.entries.length === 0}
		<div class="grid justify-items-center gap-2 py-8 text-center" data-testid="review-empty">
			<p class="font-medium">{m.review_empty()}</p>
			{#if working > 0}
				<p class="text-sm text-muted-foreground">{m.review_still_reading({ count: working })}</p>
			{/if}
		</div>
	{:else if entry}
		<div class="grid gap-4 desk:min-h-0 desk:grid-cols-[minmax(0,55fr)_minmax(0,45fr)]">
			<div
				class="grid grid-cols-2 gap-2 desk:min-h-0 desk:grid-cols-[auto_minmax(0,1fr)_auto] desk:grid-rows-[minmax(0,1fr)]"
				role="group"
				aria-label={m.review_queue()}
			>
				<Button
					variant="outline"
					class="justify-self-start desk:self-center"
					disabled={session.index === 0}
					onclick={() => void session.previous()}
					data-testid="review-previous"
				>
					<ChevronLeftIcon aria-hidden="true" />
					<span class="desk:sr-only">{m.photopage_previous()}</span>
				</Button>
				{#if isAlbum}
					<p
						class="order-last col-span-2 grid place-items-center rounded-lg border p-4 text-muted-foreground desk:order-none desk:col-span-1"
					>
						{m.review_album_entry()}
					</p>
				{:else if photo}
					<!-- a swipe changes the photo and nothing else; vertical moves still scroll -->
					<section
						class="order-last col-span-2 grid gap-3 sm:grid-cols-2 desk:order-none desk:col-span-1 desk:min-h-0 desk:grid-cols-1 desk:grid-rows-[minmax(0,1fr)_minmax(0,1fr)]"
						style="touch-action: pan-y"
						aria-label={m.review_images()}
						use:swipe={(direction: 'next' | 'previous') =>
							void (direction === 'next' ? session.next() : session.previous())}
						data-testid="review-images"
					>
						{#if photo.front}
							<SideImage
								sideId={photo.front.id}
								editVersion={photo.front.edit_version}
								alt={m.review_side_front()}
								testid="review-front"
								fill
							/>
						{/if}
						{#if photo.back}
							<SideImage
								sideId={photo.back.id}
								editVersion={photo.back.edit_version}
								alt={m.review_side_back()}
								testid="review-back"
								fill
							/>
						{:else}
							<p
								class="grid place-items-center rounded-lg border p-4 text-sm text-muted-foreground"
							>
								{m.session_back_missing()}
							</p>
						{/if}
					</section>
				{/if}
				<Button
					variant="outline"
					class="justify-self-end desk:self-center"
					disabled={session.index === session.entries.length - 1}
					onclick={() => void session.next()}
					data-testid="review-next"
				>
					<span class="desk:sr-only">{m.photopage_next()}</span>
					<ChevronRightIcon aria-hidden="true" />
				</Button>
			</div>

			<div class="grid content-start gap-2 desk:min-h-0 desk:grid-rows-[auto_minmax(0,1fr)_auto]">
				<div class="grid gap-2">
					<p
						role="status"
						class="min-h-5 text-sm text-muted-foreground"
						data-testid="review-notice"
					>
						{session.notice}
					</p>
					{#if session.finished}
						<p
							class="rounded-lg border border-primary p-3 font-medium"
							role="status"
							data-testid="review-finished"
						>
							{m.review_finished()}
							<Button variant="link" class="px-1" onclick={() => void session.reload()}>
								{m.review_check_again()}
							</Button>
						</p>
					{/if}
					{#if album?.period_text}
						<PeriodApply
							albumId={album.id}
							version={album.version}
							period={album.period_text}
							onchanged={() => void session.reload()}
						/>
					{/if}
				</div>

				{#if session.open.length > 0}
					<!-- relative keeps sr-only text inside the scroll container, so the page cannot scroll -->
					<ul
						bind:this={list}
						class="relative grid content-start gap-2 desk:min-h-0 desk:overflow-y-auto"
						aria-label={m.review_suggestions()}
						onfocusin={(event) => {
							const row = (event.target as Element).closest('[data-suggestion]');
							const at = session.open.findIndex(
								(s) => s.id === row?.getAttribute('data-suggestion')
							);
							if (at >= 0) focused = at;
						}}
					>
						{#each session.open as suggestion (suggestion.id)}
							<SuggestionRow
								bind:this={rows[suggestion.id]}
								{suggestion}
								n={numberOf(suggestion, sides)}
								{photo}
								{album}
								albumId={dateAlbum}
								busy={session.busy}
								onaccept={async (value?: unknown) => {
									// an edited value is not what the model read
									if ((await session.accept(suggestion, value)) && value === undefined)
										void offerAlias(suggestion);
								}}
								onignore={() => void session.ignore(suggestion)}
							/>
						{/each}
					</ul>
					<div
						class="sticky bottom-[var(--nav-h)] z-[5] flex flex-wrap gap-2 border-t bg-background py-2 md:bottom-0 desk:static"
					>
						<Button
							disabled={session.busy}
							onclick={() => void session.acceptAll()}
							data-testid="accept-all"
						>
							{m.review_accept_all()}
						</Button>
						<Button
							variant="outline"
							disabled={session.busy}
							onclick={() => void session.ignoreAll()}
							data-testid="ignore-all"
						>
							{m.review_ignore_all()}
						</Button>
					</div>
				{:else}
					<p class="text-sm text-muted-foreground" data-testid="review-decided">
						{m.review_decided()}
					</p>
				{/if}
			</div>
		</div>
	{/if}
</div>

<KeyHelp bind:open={helping} scope="review" />
<ConflictDialog
	title={m.review_conflict_title()}
	text={m.review_conflict_text()}
	rows={conflictRows}
	busy={session.busy}
	onkeep={() => void session.resolve(true)}
	ontake={() => void session.resolve(false)}
	oncancel={() => void session.resolve(false)}
/>
