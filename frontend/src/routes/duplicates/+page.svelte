<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { invalidate } from '$app/navigation';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import { api, type DuplicateOut } from '#lib/api/client.js';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import MergeDialog from '#lib/components/duplicates/MergeDialog.svelte';
	import PairSide from '#lib/components/duplicates/PairSide.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { setOpenCount } from '#lib/duplicates/count.svelte.js';
	import {
		mergeBody,
		pairAction,
		staleRefusal,
		suggestedSide,
		type Choice,
		type MergeField,
		type Side
	} from '#lib/duplicates/merge.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// what the page shows is what was loaded, less the pairs decided here, plus further pages
	let items = $derived(data.items);
	let next = $derived(data.next);
	let open = $derived(data.open);
	let index = $state(0);
	let picked = $state<{ key: string; side: Side } | null>(null);
	let merging = $state(false);
	let confirming = $state(false);
	let busy = $state(false);
	let loadingMore = false;
	// where to go on after the list was loaded again: the pair that was on screen
	let resume: { key: string; index: number; exact: boolean } | null = null;

	const key = (pair: DuplicateOut) => `${pair.a.id}/${pair.b.id}`;
	const pair = $derived(items[Math.min(index, items.length - 1)] as DuplicateOut | undefined);
	const side = $derived<Side>(
		pair ? (picked?.key === key(pair) ? picked.side : suggestedSide(pair)) : 'a'
	);
	const name = (s: Side) => (s === 'a' ? m.duplicates_left() : m.duplicates_right());

	// a new load starts over, or goes on where the pair was that made it necessary; the badge in
	// the navigation shows what was loaded
	$effect(() => {
		setOpenCount(data.failed ? null : data.open);
		const loaded = data.items;
		untrack(() => {
			const back = resume;
			resume = null;
			const at = back ? loaded.findIndex((p) => key(p) === back.key) : 0;
			index = Math.max(0, Math.min(at >= 0 ? at : (back?.index ?? 0), loaded.length - 1));
			if (back && at < 0) void seek(back);
		});
	});

	$effect(() => {
		if (next && items.length - index <= 3) untrack(() => void more());
	});

	// the pair, or its place, may be on a page that is not loaded yet; with `exact` the pair is
	// known to be in the list and is looked for to the end
	async function seek(back: { key: string; index: number; exact: boolean }) {
		const found = () => items.findIndex((p) => key(p) === back.key);
		while (next && found() < 0 && (back.exact || items.length <= back.index)) {
			if (loadingMore) await new Promise((done) => setTimeout(done, 50));
			else if (!(await more())) break;
		}
		const at = found();
		index = Math.max(0, Math.min(at >= 0 ? at : back.index, items.length - 1));
	}

	async function more(): Promise<boolean> {
		if (loadingMore || !next) return false;
		loadingMore = true;
		try {
			const { data: page } = await api.GET('/duplicates', {
				params: { query: { cursor: next, limit: 50 } }
			});
			if (!page) return false;
			const known = new Set(items.map(key));
			items = [...items, ...page.items.filter((p) => !known.has(key(p)))];
			next = page.next_cursor;
			open = page.open_count;
			setOpenCount(open);
			return true;
		} catch {
			// the next try comes with the next move
			return false;
		} finally {
			loadingMore = false;
		}
	}

	function decided(done: DuplicateOut) {
		items = items.filter((p) => p !== done);
		index = Math.max(0, Math.min(index, items.length - 1));
		open = Math.max(0, open - 1);
		setOpenCount(open);
	}

	// loads the list again and goes on at the pair that was on screen (or where it was)
	async function reload(current: DuplicateOut, exact = false) {
		resume = { key: key(current), index, exact };
		await invalidate('app:duplicates');
	}

	// a refusal that says the pair changed under us: the list is loaded again
	async function refused(current: DuplicateOut, response: Response, error: unknown) {
		if (!staleRefusal(response, error)) return;
		merging = false;
		confirming = false;
		await reload(current);
	}

	async function merge(picks: Partial<Record<MergeField, Choice>>) {
		const current = pair;
		if (!current || busy) return;
		busy = true;
		try {
			const { error, response } = await api.POST('/duplicates/{a}/{b}/merge', {
				params: { path: { a: current.a.id, b: current.b.id } },
				body: mergeBody(current, side, picks)
			});
			if (response.ok) {
				toast.success(m.duplicates_merged());
				merging = false;
				decided(current);
			} else {
				toast.error(errorText(error, response));
				await refused(current, response, error);
			}
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
		}
	}

	async function notDuplicate() {
		const current = pair;
		if (!current || busy) return;
		busy = true;
		try {
			const { error, response } = await api.POST('/duplicates/{a}/{b}/not-duplicate', {
				params: { path: { a: current.a.id, b: current.b.id } }
			});
			confirming = false;
			if (response.ok) {
				toast.success(m.duplicates_not_duplicate_done(), {
					duration: 10_000,
					action: { label: m.duplicates_undo(), onClick: () => void reopen(current) }
				});
				decided(current);
			} else {
				toast.error(errorText(error, response));
				await refused(current, response, error);
			}
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
		}
	}

	// takes the decision back and shows the pair again
	async function reopen(done: DuplicateOut) {
		try {
			const { error, response } = await api.POST('/duplicates/{a}/{b}/reopen', {
				params: { path: { a: done.a.id, b: done.b.id } }
			});
			if (response.ok) {
				toast.success(m.duplicates_reopened());
				await reload(done, true);
			} else {
				toast.error(errorText(error, response));
			}
		} catch {
			toast.error(m.error_unknown());
		}
	}

	function onkeydown(event: KeyboardEvent) {
		if (!pair || busy || merging || confirming) return;
		const action = pairAction(event);
		if (!action) return;
		event.preventDefault();
		if (action === 'merge') merging = true;
		else if (action === 'not') confirming = true;
		else {
			picked = { key: key(pair), side: action };
			// on a radio button the focus goes with the choice, as it does without this handler
			if ((event.target as HTMLElement).matches('input[type=radio]')) {
				document.getElementById(`keep-${action}`)?.focus();
			}
		}
	}

	const kind = (p: DuplicateOut) =>
		p.kind === 'identical'
			? m.duplicates_kind_identical()
			: p.rotation
				? m.duplicates_kind_rotated({ degrees: p.rotation })
				: m.duplicates_kind_similar();
</script>

<svelte:window {onkeydown} />

<div class="mx-auto grid max-w-5xl gap-4 p-4">
	<PageTitle title={m.duplicates_title()} />
	<h1 class="text-xl font-semibold">{m.duplicates_title()}</h1>
	<p class="text-sm text-muted-foreground">{m.duplicates_intro()}</p>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.duplicates_load_failed()}</p>
	{:else if !pair}
		<p class="py-8 text-center text-muted-foreground" data-testid="duplicates-empty">
			{m.duplicates_empty()}
		</p>
	{:else}
		<div class="flex flex-wrap items-center justify-between gap-2">
			<p role="status" class="text-sm font-medium" data-testid="position">
				{m.duplicates_position({
					position: Math.min(index, items.length - 1) + 1,
					count: Math.max(open, items.length)
				})}
			</p>
			<div class="flex gap-2">
				<Button
					variant="outline"
					disabled={index <= 0}
					onclick={() => (index = Math.max(0, index - 1))}
				>
					<ChevronLeftIcon aria-hidden="true" />
					{m.duplicates_previous()}
				</Button>
				<Button
					variant="outline"
					disabled={index >= items.length - 1}
					onclick={() => (index = Math.min(items.length - 1, index + 1))}
				>
					{m.duplicates_next()}
					<ChevronRightIcon aria-hidden="true" />
				</Button>
			</div>
		</div>
		<p class="text-sm" data-testid="kind">{kind(pair)}</p>

		<fieldset class="grid grid-cols-2 gap-2 sm:gap-4" data-testid="pair">
			<legend class="sr-only">{m.duplicates_choose()}</legend>
			{#each ['a', 'b'] as const as s (s)}
				<PairSide
					photo={pair[s]}
					name={name(s)}
					side={s}
					kept={side === s}
					suggested={pair.suggested_keep === pair[s].id}
					onpick={() => (picked = { key: key(pair), side: s })}
				/>
			{/each}
		</fieldset>

		<div class="flex flex-wrap gap-2">
			<Button disabled={busy} data-testid="merge" onclick={() => (merging = true)}>
				{side === 'a' ? m.duplicates_merge_left() : m.duplicates_merge_right()}
			</Button>
			<Button
				variant="outline"
				disabled={busy}
				data-testid="not-duplicate"
				onclick={() => (confirming = true)}
			>
				{m.duplicates_not_duplicate()}
			</Button>
		</div>
		<p class="text-sm text-muted-foreground">{m.duplicates_keys()}</p>
	{/if}
</div>

<ConfirmDialog
	open={confirming}
	title={m.duplicates_not_duplicate_title()}
	description={m.duplicates_not_duplicate_text()}
	confirm={m.duplicates_not_duplicate()}
	focusConfirm
	onconfirm={() => void notDuplicate()}
	oncancel={() => (confirming = false)}
/>

{#if merging && pair}
	<MergeDialog
		keeper={pair[side]}
		other={pair[side === 'a' ? 'b' : 'a']}
		keeperName={name(side)}
		otherName={name(side === 'a' ? 'b' : 'a')}
		{busy}
		onconfirm={merge}
		oncancel={() => (merging = false)}
	/>
{/if}
