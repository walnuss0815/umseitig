<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import type { BulkAction } from '#lib/import/selection.svelte.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		count,
		busy,
		onaction,
		onclear
	}: {
		count: number;
		busy: boolean;
		onaction: (action: BulkAction) => void;
		onclear: () => void;
	} = $props();
</script>

<p role="status" class="sr-only">{count > 0 ? m.select_count({ count }) : ''}</p>
{#if count > 0}
	<!-- Sticks above the bottom navigation on phones. -->
	<section
		aria-label={m.select_bar()}
		class="sticky bottom-16 z-10 flex flex-wrap items-center gap-2 rounded-lg border bg-background p-2 shadow-lg md:bottom-4"
	>
		<span aria-hidden="true" class="px-2 text-sm font-medium">{m.select_count({ count })}</span>
		<Button variant="outline" class="h-11 px-3" disabled={busy} onclick={() => onaction('discard')}>
			{m.check_discard()}
		</Button>
		<Button variant="outline" class="h-11 px-3" disabled={busy} onclick={() => onaction('no_back')}>
			{m.check_no_back()}
		</Button>
		<Button
			variant="outline"
			class="h-11 px-3"
			disabled={busy}
			onclick={() => onaction('looks_right')}
		>
			{m.check_looks_right()}
		</Button>
		<Button variant="ghost" class="h-11 px-3" disabled={busy} onclick={onclear}>
			{m.select_clear()}
		</Button>
	</section>
{/if}
