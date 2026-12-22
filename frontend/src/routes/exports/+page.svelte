<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { resolve } from '$app/paths';
	import { api, type RunOut } from '#lib/api/client.js';
	import RunSummary from '#lib/components/export/RunSummary.svelte';
	import { startPolling } from '#lib/export/poll.js';
	import { formatWhen, isOpen } from '#lib/export/runs.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	// The last good answer: a failed update leaves it standing and says so.
	let latest = $state<RunOut[] | null>(null);
	let updateFailed = $state(false);
	const runs = $derived(latest ?? data.runs);

	async function refresh() {
		try {
			const { data: fresh } = await api.GET('/exports');
			if (fresh) latest = fresh;
			updateFailed = !fresh;
		} catch {
			updateFailed = true;
		}
	}

	// What is not finished moves on by itself: ask again until it is, also after a failed answer.
	const keepAsking = $derived(runs.some(isOpen) || updateFailed || (data.failed && !latest));
	$effect(() => {
		if (keepAsking) return startPolling(refresh);
	});
</script>

<div class="grid gap-4 p-4">
	<PageTitle title={m.exports_title()} />
	<h1 class="text-xl font-semibold">{m.exports_title()}</h1>

	{#if updateFailed && runs.length > 0}
		<p role="status" class="text-sm text-amber-700 dark:text-amber-400" data-testid="update-failed">
			{m.export_update_failed()}
		</p>
	{/if}
	{#if data.failed && !latest}
		<p role="alert" class="text-sm text-destructive">{m.exports_load_failed()}</p>
	{:else if runs.length === 0}
		<p class="py-8 text-center text-muted-foreground">{m.exports_empty()}</p>
	{:else}
		<ul class="grid gap-3" aria-label={m.exports_title()}>
			{#each runs as run (run.id)}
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
