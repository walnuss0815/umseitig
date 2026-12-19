<script lang="ts">
	import { invalidate } from '$app/navigation';
	import { resolve } from '$app/paths';
	import RunSummary from '#lib/components/export/RunSummary.svelte';
	import { formatWhen, isOpen, POLL_MS } from '#lib/export/runs.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// What is not finished moves on by itself: ask again until it is.
	const open = $derived(data.runs.some(isOpen));
	$effect(() => {
		if (!open) return;
		const timer = setInterval(() => void invalidate('app:exports'), POLL_MS);
		return () => clearInterval(timer);
	});
</script>

<div class="grid gap-4 p-4">
	<h1 class="text-xl font-semibold">{m.exports_title()}</h1>

	{#if data.failed}
		<p role="alert" class="text-sm text-destructive">{m.exports_load_failed()}</p>
	{:else if data.runs.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.exports_empty()}</p>
	{:else}
		<ul class="grid gap-3" aria-label={m.exports_title()}>
			{#each data.runs as run (run.id)}
				<li class="rounded-lg border p-3">
					<RunSummary {run} />
					<a
						href={resolve('/exports/[id]', { id: run.id })}
						aria-label="{m.exports_details()}: {run.target_name}, {formatWhen(run.started_at)}"
						class="mt-2 inline-flex min-h-11 items-center text-sm underline-offset-4 hover:underline"
						data-testid="run-link"
					>
						{m.exports_details()}
					</a>
				</li>
			{/each}
		</ul>
	{/if}
</div>
