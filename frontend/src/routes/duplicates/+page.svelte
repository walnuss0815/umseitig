<script lang="ts">
	import { invalidate } from '$app/navigation';
	import ChevronLeftIcon from '@lucide/svelte/icons/chevron-left';
	import ChevronRightIcon from '@lucide/svelte/icons/chevron-right';
	import { toast } from 'svelte-sonner';
	import { untrack } from 'svelte';
	import { api, type DuplicateOut } from '#lib/api/client.js';
	import MergeDialog from '#lib/components/duplicates/MergeDialog.svelte';
	import PairSide from '#lib/components/duplicates/PairSide.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { duplicates } from '#lib/duplicates/count.svelte.js';
	import {
		mergeBody,
		pairAction,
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
	let busy = $state(false);
	let loadingMore = false;

	const key = (pair: DuplicateOut) => `${pair.a.id}/${pair.b.id}`;
	const pair = $derived(items[Math.min(index, items.length - 1)] as DuplicateOut | undefined);
	const side = $derived<Side>(
		pair ? (picked?.key === key(pair) ? picked.side : suggestedSide(pair)) : 'a'
	);
	const name = (s: Side) => (s === 'a' ? m.duplicates_left() : m.duplicates_right());

	// a new load starts over; the badge in the navigation shows what was loaded
	$effect(() => {
		duplicates.open = data.failed ? null : data.open;
		void data.items;
		untrack(() => (index = 0));
	});

	$effect(() => {
		if (next && items.length - index <= 3) untrack(() => void more());
	});

	async function more() {
		if (loadingMore || !next) return;
		loadingMore = true;
		try {
			const { data: page } = await api.GET('/duplicates', {
				params: { query: { cursor: next, limit: 50 } }
			});
			if (!page) return;
			const known = new Set(items.map(key));
			items = [...items, ...page.items.filter((p) => !known.has(key(p)))];
			next = page.next_cursor;
			open = page.open_count;
			duplicates.open = open;
		} catch {
			// the next try comes with the next move
		} finally {
			loadingMore = false;
		}
	}

	function decided(done: DuplicateOut) {
		items = items.filter((p) => p !== done);
		open = Math.max(0, open - 1);
		duplicates.open = open;
	}

	// a refusal of the pair itself: it changed under us, so the list starts over
	async function refused(response: Response) {
		if (response.status === 404 || response.status === 409) {
			merging = false;
			await invalidate('app:duplicates');
		}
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
				await refused(response);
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
			if (response.ok) {
				toast.success(m.duplicates_not_duplicate_done());
				decided(current);
			} else {
				toast.error(errorText(error, response));
				await refused(response);
			}
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
		}
	}

	function onkeydown(event: KeyboardEvent) {
		if (!pair || busy || merging) return;
		const action = pairAction(event);
		if (!action) return;
		event.preventDefault();
		if (action === 'merge') merging = true;
		else if (action === 'not') void notDuplicate();
		else picked = { key: key(pair), side: action };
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
				onclick={() => void notDuplicate()}
			>
				{m.duplicates_not_duplicate()}
			</Button>
		</div>
		<p class="text-sm text-muted-foreground">{m.duplicates_keys()}</p>
	{/if}
</div>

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
