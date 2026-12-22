<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { toast } from 'svelte-sonner';
	import { api, type RunDetail } from '#lib/api/client.js';
	import RunSummary from '#lib/components/export/RunSummary.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { codeText, errorText } from '#lib/errors.js';
	import { startPolling } from '#lib/export/poll.js';
	import { isOpen } from '#lib/export/runs.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();

	let retrying = $state(false);
	// takes focus when the button that was pressed is gone
	let heading = $state<HTMLElement>();

	// The last good answer: a failed update leaves it standing and says so.
	let latest = $state<RunDetail | null>(null);
	let updateFailed = $state(false);
	const run = $derived(latest?.id === page.params.id ? latest : data.run);

	async function refresh() {
		try {
			const { data: fresh } = await api.GET('/exports/{run_id}', {
				params: { path: { run_id: page.params.id ?? '' } }
			});
			if (fresh) latest = fresh;
			updateFailed = !fresh;
		} catch {
			updateFailed = true;
		}
	}

	// asks again until the run is over, also after a failed answer, and while it never loaded
	const keepAsking = $derived(
		(run !== null && isOpen(run)) || updateFailed || (!run && !data.missing)
	);
	$effect(() => {
		if (keepAsking) return startPolling(refresh);
	});

	async function retry(photoId?: string) {
		if (!run || retrying) return;
		retrying = true;
		try {
			const { error, response } = await api.POST('/exports/{run_id}/retry', {
				params: { path: { run_id: run.id } },
				body: photoId ? { photo_ids: [photoId] } : null
			});
			if (!response.ok) toast.error(errorText(error, response));
			else {
				toast.success(m.export_retry_started());
				heading?.focus();
			}
		} catch {
			toast.error(m.error_unknown());
		}
		await refresh();
		retrying = false;
	}
</script>

<div class="grid gap-4 p-4">
	<p class="text-sm text-muted-foreground">
		<a href={resolve('/exports')} class="underline-offset-4 hover:underline">
			{m.exports_title()}
		</a>
	</p>
	<PageTitle title={m.export_run_title()} />
	<h1 bind:this={heading} tabindex="-1" class="text-xl font-semibold">{m.export_run_title()}</h1>

	{#if updateFailed && run}
		<p role="status" class="text-sm text-amber-700 dark:text-amber-400" data-testid="update-failed">
			{m.export_update_failed()}
		</p>
	{/if}
	{#if !run}
		<p role="alert" class="py-8 text-center text-muted-foreground">
			{data.missing ? m.export_run_missing() : m.exports_load_failed()}
		</p>
	{:else}
		<div class="rounded-lg border p-3"><RunSummary {run} /></div>

		{#if run.failed.length > 0}
			<section class="grid gap-2" aria-labelledby="failed-heading">
				<div class="flex flex-wrap items-center justify-between gap-2">
					<h2 id="failed-heading" class="text-lg font-semibold">
						{m.export_failed_title({ count: run.counts.failed ?? run.failed.length })}
					</h2>
					<Button variant="outline" disabled={retrying} onclick={() => retry()}>
						{m.export_retry_all()}
					</Button>
				</div>
				<ul class="grid gap-2">
					{#each run.failed as item (item.photo_id)}
						<li
							class="flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3"
							data-testid="failed-item"
						>
							<div class="min-w-0 text-sm">
								<a
									href={resolve('/photos/[id]', { id: item.photo_id })}
									class="font-medium break-words underline-offset-4 hover:underline"
								>
									{item.file_name ?? item.photo_id}
								</a>
								{#if item.album_name}
									<span class="text-muted-foreground">({item.album_name})</span>
								{/if}
								<p class="text-destructive" data-testid="failed-reason">
									{item.error ? codeText(item.error) : m.error_unknown()}
									{#if item.error}
										<span class="text-muted-foreground">[{item.error}]</span>
									{/if}
								</p>
							</div>
							<Button
								variant="outline"
								disabled={retrying}
								aria-label="{m.export_retry()}: {item.file_name ?? item.photo_id}"
								onclick={() => retry(item.photo_id)}
							>
								{m.export_retry()}
							</Button>
						</li>
					{/each}
				</ul>
			</section>
		{/if}
	{/if}
</div>
