<script lang="ts">
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import { tick, untrack } from 'svelte';
	import { toast } from 'svelte-sonner';
	import {
		api,
		type CheckOut,
		type LoadOut,
		type PairOut,
		type SessionOut,
		type SideOut
	} from '#lib/api/client.js';
	import AddBackButton from '#lib/components/import/AddBackButton.svelte';
	import ConfirmDialog from '#lib/components/import/ConfirmDialog.svelte';
	import ModeSwitch from '#lib/components/import/ModeSwitch.svelte';
	import PairCard from '#lib/components/import/PairCard.svelte';
	import SelectAll from '#lib/components/import/SelectAll.svelte';
	import SelectBox from '#lib/components/import/SelectBox.svelte';
	import SelectionBar from '#lib/components/import/SelectionBar.svelte';
	import SidePreview from '#lib/components/import/SidePreview.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { warningLines, warningText } from '#lib/import/labels.js';
	import {
		backCard,
		loadCards,
		pairCard,
		Selection,
		type BulkAction
	} from '#lib/import/selection.svelte.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	// A pair (`photo` set, `side` is its front) or a waiting back, with the load it sits in.
	type Item = {
		id: string;
		side: SideOut;
		photo: PairOut | null;
		session: SessionOut | null;
		load: LoadOut | null;
	};

	let { data }: PageProps = $props();

	// The load gives null when the request failed; the last good data stays on screen then.
	let check = $state<CheckOut | null>(null);
	$effect.pre(() => {
		if (data.check) check = data.check;
	});

	const selection = new Selection();
	// Selected cards that are gone from fresh data are forgotten.
	$effect.pre(() => {
		const cards = [
			...(check?.sessions.flatMap((session) => session.loads.flatMap(loadCards)) ?? []),
			...(check?.unsessioned.waiting_backs.map(backCard) ?? [])
		];
		untrack(() => selection.sync(cards));
	});

	let busy = $state(false);
	let discarding = $state<Item | null>(null);
	let attaching = $state<Item | null>(null);
	let heading: HTMLElement | undefined;

	// A pending "discard" of several images, waiting for the confirm dialog.
	let plan = $state<{
		title: string;
		confirm: string;
		photos: number;
		backs: number;
		run: () => unknown;
	} | null>(null);

	const unsessioned = $derived(check?.unsessioned ?? { waiting_backs: [], warnings: [] });
	const nothing = $derived(
		(check?.sessions.length ?? 0) === 0 &&
			unsessioned.waiting_backs.length === 0 &&
			unsessioned.warnings.length === 0
	);

	// Warnings of one file share a "Looks right". It only clears the blank and photo-like flags, and
	// needs the file id (an older backend sends none).
	const looseGroups = $derived.by(() => {
		const groups: { fileId: string | null; codes: string[] }[] = [];
		for (const { file_id, code } of unsessioned.warnings) {
			const group = file_id ? groups.find((g) => g.fileId === file_id) : undefined;
			if (group) group.codes.push(code);
			else groups.push({ fileId: file_id, codes: [code] });
		}
		return groups;
	});

	const unsessionedCards = $derived(unsessioned.waiting_backs.map(backCard));
	const cardOf = (item: Item) => (item.photo ? pairCard(item.photo) : backCard(item.side));
	const orderOf = (item: Item) => (item.load ? loadCards(item.load) : unsessionedCards);
	const isOwner = (session: SessionOut) =>
		data.user?.role === 'admin' || data.user?.id === session.owner.id;

	const canSwap = (item: Item) => item.photo?.back != null;
	const canAttach = (item: Item) =>
		item.photo !== null && item.photo.back === null && (item.load?.waiting_backs.length ?? 0) > 0;
	const canShift = (item: Item) => item.session?.pairing_mode === 'scan_order';
	const canConfirm = (item: Item) => (item.load?.warnings.length ?? 0) > 0;

	const shortcuts: {
		key: string;
		label: () => string;
		can: (item: Item) => boolean;
		run: (item: Item) => unknown;
	}[] = [
		{ key: 's', label: m.check_swap, can: canSwap, run: swap },
		{ key: 'n', label: m.check_no_back, can: canSwap, run: noBack },
		{ key: 'a', label: m.check_attach, can: canAttach, run: (item) => (attaching = item) },
		{ key: 'h', label: m.check_shift, can: canShift, run: shift },
		{ key: 'd', label: m.check_discard, can: () => true, run: (item) => (discarding = item) },
		{
			key: 'c',
			label: m.check_looks_right,
			can: canConfirm,
			run: (item) => item.session && item.load && confirm(item.session, item.load)
		}
	];

	function cards() {
		return Array.from(document.querySelectorAll<HTMLElement>('[data-card]'));
	}

	// Reloads the check and puts focus back on the photo or its neighbour.
	async function reload(id: string) {
		selection.clear();
		const index = cards().findIndex((card) => card.dataset.card === id);
		await invalidate('app:import-check');
		await tick();
		const now = cards();
		(
			now.find((card) => card.dataset.card === id) ??
			now[Math.min(index, now.length - 1)] ??
			heading
		)?.focus({ preventScroll: true });
	}

	async function run(id: string, call: () => Promise<{ error?: unknown; response: Response }>) {
		if (busy) return;
		busy = true;
		try {
			const { error, response } = await call();
			if (error) {
				// a stale view also answers 404 once a shift replaced its photos
				toast.error(
					response.status === 404 ? m.error_version_conflict() : errorText(error, response)
				);
			}
		} catch {
			toast.error(m.error_unknown());
		}
		try {
			await reload(id);
		} finally {
			busy = false;
		}
	}

	const photoBody = (item: Item) => ({
		photo_id: item.photo?.photo_id ?? '',
		version: item.photo?.version ?? 0
	});

	function swap(item: Item) {
		return run(item.id, () => api.POST('/pairs/swap', { body: photoBody(item) }));
	}

	function noBack(item: Item) {
		return run(item.id, () => api.POST('/pairs/no-back', { body: photoBody(item) }));
	}

	function attach(item: Item, side: SideOut) {
		attaching = null;
		return run(item.id, () =>
			api.POST('/pairs/attach', { body: { ...photoBody(item), side_id: side.id } })
		);
	}

	function sideBody(item: Item) {
		return {
			side_id: item.side.id,
			photo_id: item.photo?.photo_id ?? null,
			version: item.photo?.version ?? null
		};
	}

	function shift(item: Item) {
		return run(item.id, () => api.POST('/pairs/shift', { body: sideBody(item) }));
	}

	function discard(item: Item) {
		discarding = null;
		return run(item.id, () => api.POST('/pairs/discard', { body: sideBody(item) }));
	}

	function confirm(session: SessionOut, load: LoadOut) {
		const anchor = load.pairs[0]?.photo_id ?? load.waiting_backs[0]?.id ?? '';
		return run(anchor, () =>
			api.POST('/loads/confirm', { body: { session_id: session.id, number: load.number } })
		);
	}

	function confirmFile(fileId: string) {
		return run('', () => api.POST('/loads/confirm', { body: { file_id: fileId } }));
	}

	function bulk(action: BulkAction) {
		const items = selection.items;
		return run(selection.first, async () => {
			const result = await api.POST('/pairs/bulk', { body: { action, items } });
			if (result.data) {
				const { changed } = result.data;
				if (action === 'looks_right' && changed === 0) toast.info(m.bulk_nothing());
				else toast.success(m.bulk_done({ count: changed }));
			}
			return result;
		});
	}

	function planDiscard(
		title: string,
		confirm: string,
		photos: number,
		backs: number,
		run: () => unknown
	) {
		plan = { title, confirm, photos, backs, run };
	}

	function planSelected() {
		const photos = selection.photos;
		planDiscard(
			m.discard_selected_title(),
			m.check_discard(),
			photos,
			selection.count - photos,
			() => bulk('discard')
		);
	}

	function planAll(session: SessionOut, load?: LoadOut) {
		const loads = load ? [load] : session.loads;
		planDiscard(
			m.discard_all_title(),
			m.discard_all(),
			loads.reduce((sum, l) => sum + l.pairs.length, 0),
			loads.reduce((sum, l) => sum + l.waiting_backs.length, 0),
			() =>
				run('', () =>
					api.POST('/loads/discard-all', { body: { session_id: session.id, number: load?.number } })
				)
		);
	}

	function clearSelection() {
		selection.clear();
		heading?.focus();
	}

	function onKey(event: KeyboardEvent, item: Item) {
		if (event.ctrlKey || event.altKey || event.metaKey || busy) return;
		if ((event.target as HTMLElement).closest('input, textarea, select, [contenteditable]')) return;
		const key = event.key.toLowerCase();
		if (key === 'x') {
			selection.toggle(cardOf(item), orderOf(item));
			event.preventDefault();
			return;
		}
		const step = { arrowright: 1, j: 1, arrowleft: -1, k: -1 }[key];
		if (step) {
			const all = cards();
			all[all.indexOf(event.currentTarget as HTMLElement) + step]?.focus();
			event.preventDefault();
			return;
		}
		const shortcut = shortcuts.find((entry) => entry.key === key);
		if (shortcut?.can(item)) {
			event.preventDefault();
			shortcut.run(item);
		}
	}

	const flagged = (load: LoadOut | null, item: Item) =>
		load?.warnings.some((w) => w.side_id === item.side.id || w.side_id === item.photo?.back?.id) ??
		false;
</script>

{#snippet buttons(item: Item)}
	<div class="flex flex-wrap gap-2">
		{#if item.photo}
			<Button
				variant="outline"
				class="h-11 px-3"
				disabled={busy || !canSwap(item)}
				aria-keyshortcuts="S"
				onclick={() => swap(item)}
			>
				{m.check_swap()}
			</Button>
			<Button
				variant="outline"
				class="h-11 px-3"
				disabled={busy || !canSwap(item)}
				aria-keyshortcuts="N"
				onclick={() => noBack(item)}
			>
				{m.check_no_back()}
			</Button>
			<Button
				variant="outline"
				class="h-11 px-3"
				disabled={busy || !canAttach(item)}
				aria-keyshortcuts="A"
				onclick={() => (attaching = item)}
			>
				{m.check_attach()}
			</Button>
		{/if}
		{#if canShift(item)}
			<Button
				variant="outline"
				class="h-11 px-3"
				disabled={busy}
				aria-keyshortcuts="H"
				onclick={() => shift(item)}
			>
				{m.check_shift()}
			</Button>
		{/if}
		<Button
			variant="outline"
			class="h-11 px-3"
			disabled={busy}
			aria-keyshortcuts="D"
			onclick={() => (discarding = item)}
		>
			{m.check_discard()}
		</Button>
		{#if item.photo}
			<AddBackButton
				photoId={item.photo.photo_id}
				version={item.photo.version}
				onDone={() => reload(item.id)}
			/>
		{/if}
	</div>
{/snippet}

{#snippet flag()}
	<p class="flex items-center gap-1 text-xs font-medium text-amber-700 dark:text-amber-400">
		<TriangleAlertIcon class="size-3.5" aria-hidden="true" />
		{m.check_flagged()}
	</p>
{/snippet}

{#snippet pairView(item: Item, pair: PairOut)}
	<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
	<div
		role="group"
		tabindex="0"
		data-card={item.id}
		data-testid="pair"
		aria-label={m.check_pair({ file: pair.front.file_name })}
		class="rounded-lg focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
		onkeydown={(event) => onKey(event, item)}
	>
		<PairCard {pair} {busy} onBackAdded={() => reload(item.id)}>
			{#snippet actions()}
				<SelectBox
					{selection}
					card={cardOf(item)}
					order={orderOf(item)}
					file={pair.front.file_name}
				/>
				{#if flagged(item.load, item)}{@render flag()}{/if}
				{@render buttons(item)}
			{/snippet}
		</PairCard>
	</div>
{/snippet}

{#snippet backView(item: Item)}
	<!-- svelte-ignore a11y_no_noninteractive_tabindex, a11y_no_noninteractive_element_interactions -->
	<div
		role="group"
		tabindex="0"
		data-card={item.id}
		data-testid="waiting-back"
		aria-label={m.check_back_of({ file: item.side.file_name })}
		class="grid gap-2 rounded-lg border p-2 focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
		onkeydown={(event) => onKey(event, item)}
	>
		<SidePreview
			side={item.side}
			size="400"
			alt={m.session_pair_back({ file: item.side.file_name })}
		/>
		<p class="truncate text-xs text-muted-foreground">{item.side.file_name}</p>
		<SelectBox {selection} card={cardOf(item)} order={orderOf(item)} file={item.side.file_name} />
		{#if flagged(item.load, item)}{@render flag()}{/if}
		{@render buttons(item)}
	</div>
{/snippet}

<div class="mx-auto grid max-w-4xl gap-6 p-4">
	<div class="grid gap-1">
		<p class="text-sm text-muted-foreground">
			<a href={resolve('/import')} class="underline-offset-4 hover:underline">{m.import_title()}</a>
		</p>
		<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">{m.check_title()}</h1>
		<p class="text-sm text-muted-foreground">{m.check_intro()}</p>
	</div>

	{#if data.check === null}
		<p role="alert" class="text-sm text-destructive">{m.error_unknown()}</p>
	{/if}

	{#if nothing && data.check !== null}
		<p class="text-sm text-muted-foreground">{m.check_empty()}</p>
	{/if}

	{#each check?.sessions ?? [] as session (session.id)}
		<section class="grid gap-4" aria-labelledby="session-{session.id}">
			<div class="grid gap-1">
				<h2 id="session-{session.id}" class="text-lg font-semibold break-words">
					{session.album?.name ?? m.upload_album_none()}
				</h2>
				<p class="text-sm text-muted-foreground">
					<a
						href={resolve('/import/sessions/[id]', { id: session.id })}
						class="underline-offset-4 hover:underline"
					>
						{m.session_title()}
					</a>
					· {session.owner.display_name}
				</p>
			</div>
			<ModeSwitch {session} owner={isOwner(session)} withSelect onSwitched={() => reload('')} />
			{#if session.loads.length > 0}
				<div>
					<Button
						variant="outline"
						class="h-11 px-3"
						disabled={busy}
						onclick={() => planAll(session)}
					>
						{m.discard_all_session()}
					</Button>
				</div>
			{/if}
			{#each session.loads as load (load.number)}
				{@const cards = loadCards(load)}
				<section class="grid gap-3" aria-labelledby="load-{session.id}-{load.number}">
					<div class="flex flex-wrap items-center justify-between gap-2">
						<h3 id="load-{session.id}-{load.number}" class="font-semibold">
							{m.session_load({ number: load.number })}
						</h3>
						<div class="flex flex-wrap items-center gap-2">
							{#if cards.length > 0}
								<SelectAll {selection} {cards} label={m.select_all_load({ number: load.number })} />
								<Button
									variant="outline"
									class="h-11 px-3"
									disabled={busy}
									onclick={() => planAll(session, load)}
								>
									{m.discard_all_load({ number: load.number })}
								</Button>
							{/if}
							{#if load.warnings.length > 0}
								<Button class="h-11 px-3" disabled={busy} onclick={() => confirm(session, load)}>
									{m.check_looks_right()}
								</Button>
							{/if}
						</div>
					</div>
					{#if load.warnings.length > 0}
						<ul class="list-inside list-disc rounded-lg border border-amber-500 p-3 text-sm">
							{#each warningLines(load, session) as line, index (index)}
								<li>{line}</li>
							{/each}
						</ul>
					{/if}
					{#if load.pairs.length > 0}
						<ul class="grid grid-cols-1 gap-3 min-[480px]:grid-cols-2">
							{#each load.pairs as pair (pair.photo_id)}
								<li>
									{@render pairView(
										{ id: pair.photo_id, side: pair.front, photo: pair, session, load },
										pair
									)}
								</li>
							{/each}
						</ul>
					{/if}
					{#if load.waiting_backs.length > 0}
						<h4 class="font-medium">{m.session_waiting_backs()}</h4>
						<ul class="grid grid-cols-1 gap-3 min-[480px]:grid-cols-2">
							{#each load.waiting_backs as side (side.id)}
								<li>{@render backView({ id: side.id, side, photo: null, session, load })}</li>
							{/each}
						</ul>
					{/if}
				</section>
			{/each}
		</section>
	{/each}

	{#if unsessioned.waiting_backs.length > 0 || unsessioned.warnings.length > 0}
		<section class="grid gap-3" aria-labelledby="unsessioned">
			<h2 id="unsessioned" class="text-lg font-semibold">{m.check_unsessioned()}</h2>
			<p class="text-sm text-muted-foreground">{m.check_unsessioned_hint()}</p>
			{#if unsessionedCards.length > 0}
				<SelectAll {selection} cards={unsessionedCards} label={m.select_all()} />
			{/if}
			{#each looseGroups as group, index (group.fileId ?? `none-${index}`)}
				<div
					class="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-500 p-3 text-sm"
				>
					<ul class="list-inside list-disc">
						{#each group.codes as code, position (position)}
							<li>{warningText(code)}</li>
						{/each}
					</ul>
					{#if group.fileId && group.codes.some((code) => code === 'blank_front' || code === 'photo_like_back')}
						{@const fileId = group.fileId}
						<Button class="h-11 px-3" disabled={busy} onclick={() => confirmFile(fileId)}>
							{m.check_looks_right()}
						</Button>
					{/if}
				</div>
			{/each}
			<ul class="grid grid-cols-1 gap-3 min-[480px]:grid-cols-2">
				{#each unsessioned.waiting_backs as side (side.id)}
					<li>{@render backView({ id: side.id, side, photo: null, session: null, load: null })}</li>
				{/each}
			</ul>
		</section>
	{/if}

	<section class="grid gap-2" aria-labelledby="shortcuts">
		<h2 id="shortcuts" class="text-lg font-semibold">{m.check_shortcuts()}</h2>
		<p class="text-sm text-muted-foreground">{m.check_shortcuts_hint()}</p>
		<dl class="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-sm">
			<dt>
				<kbd class="rounded border px-1.5 font-mono">← →</kbd>
				<kbd class="rounded border px-1.5 font-mono">j k</kbd>
			</dt>
			<dd>{m.check_key_move()}</dd>
			<dt><kbd class="rounded border px-1.5 font-mono">x</kbd></dt>
			<dd>{m.check_key_select()}</dd>
			{#each shortcuts as shortcut (shortcut.key)}
				<dt><kbd class="rounded border px-1.5 font-mono">{shortcut.key}</kbd></dt>
				<dd>{shortcut.label()}</dd>
			{/each}
		</dl>
	</section>

	<SelectionBar
		count={selection.count}
		{busy}
		onaction={(action: BulkAction) => (action === 'discard' ? planSelected() : bulk(action))}
		onclear={clearSelection}
	/>
</div>

<ConfirmDialog
	open={plan !== null}
	title={plan?.title ?? ''}
	description={plan ? m.discard_many_text({ photos: plan.photos, backs: plan.backs }) : ''}
	confirm={plan?.confirm ?? ''}
	destructive
	onconfirm={() => {
		const next = plan;
		plan = null;
		next?.run();
	}}
	oncancel={() => (plan = null)}
/>

<Dialog.Root open={discarding !== null} onOpenChange={(open) => !open && (discarding = null)}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.check_discard_title()}</Dialog.Title>
			<Dialog.Description>
				{discarding?.photo ? m.check_discard_photo() : m.check_discard_back()}
			</Dialog.Description>
		</Dialog.Header>
		<Dialog.Footer>
			<Button variant="outline" class="h-11" onclick={() => (discarding = null)}>
				{m.check_cancel()}
			</Button>
			<Button variant="destructive" class="h-11" onclick={() => discarding && discard(discarding)}>
				{m.check_discard()}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>

<Dialog.Root open={attaching !== null} onOpenChange={(open) => !open && (attaching = null)}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.check_attach_title()}</Dialog.Title>
			<Dialog.Description>
				{m.check_attach_text({ file: attaching?.side.file_name ?? '' })}
			</Dialog.Description>
		</Dialog.Header>
		<ul class="grid grid-cols-2 gap-3">
			{#each attaching?.load?.waiting_backs ?? [] as side (side.id)}
				<li>
					<button
						type="button"
						class="grid min-h-11 w-full gap-1 rounded-lg border p-2 text-left text-xs hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
						onclick={() => attaching && attach(attaching, side)}
					>
						<SidePreview {side} size="400" alt="" />
						<span class="truncate">{side.file_name}</span>
					</button>
				</li>
			{/each}
		</ul>
	</Dialog.Content>
</Dialog.Root>
