<script lang="ts">
	import type { Snippet } from 'svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { BULK_LIMIT } from '#lib/selection.svelte.js';

	// `actions` gets whether the buttons are disabled (an action runs, or too much is selected).
	let {
		count,
		busy,
		actions,
		onclear
	}: {
		count: number;
		busy: boolean;
		actions: Snippet<[boolean]>;
		onclear: () => void;
	} = $props();

	const tooMany = $derived(count > BULK_LIMIT);

	let bar = $state<HTMLElement>();
	let height = $state(0);

	// Keeps focused elements scrolled clear of the bar (WCAG 2.4.11).
	$effect(() => {
		if (!bar) return;
		const offset = parseFloat(getComputedStyle(bar).bottom) || 0;
		const root = document.documentElement;
		root.style.scrollPaddingBottom = `${offset + height + 8}px`;
		return () => root.style.removeProperty('scroll-padding-bottom');
	});
</script>

<p role="status" class="sr-only">
	{count > 0 ? m.select_count({ count }) : ''}
	{tooMany ? m.select_too_many() : ''}
</p>
{#if count > 0}
	<!-- Sticks above the bottom navigation on phones. -->
	<section
		bind:this={bar}
		bind:clientHeight={height}
		aria-label={m.select_bar()}
		class="sticky bottom-[var(--nav-h,4rem)] z-10 flex flex-wrap items-center gap-2 rounded-lg border bg-background p-2 shadow-lg md:bottom-4"
	>
		<span aria-hidden="true" class="px-2 text-sm font-medium">{m.select_count({ count })}</span>
		{#if tooMany}
			<span class="w-full px-2 text-sm text-destructive">{m.select_too_many()}</span>
		{/if}
		{@render actions(busy || tooMany)}
		<Button variant="ghost" class="px-3" disabled={busy} onclick={onclear}>
			{m.select_clear()}
		</Button>
	</section>
{/if}
