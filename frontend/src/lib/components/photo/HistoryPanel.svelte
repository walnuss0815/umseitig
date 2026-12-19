<script lang="ts">
	import { toast } from 'svelte-sonner';
	import { api, type HistoryOut, type PhotoOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { describeValue, fieldLabel } from '#lib/photos/history.js';

	let {
		photoId,
		version,
		albums,
		canUndo,
		onphoto,
		onreload
	}: {
		photoId: string;
		// the entries are fetched again when this changes
		version: number;
		albums: Map<string, string>;
		canUndo: boolean;
		onphoto: (photo: PhotoOut) => void;
		onreload: () => void;
	} = $props();

	let entries = $state<HistoryOut[] | null>(null);
	let failed = $state(false);
	let busy = $state(false);

	$effect(() => {
		void version;
		const id = photoId;
		const controller = new AbortController();
		void (async () => {
			try {
				const { data } = await api.GET('/photos/{photo_id}/history', {
					params: { path: { photo_id: id } },
					signal: controller.signal
				});
				if (controller.signal.aborted) return;
				entries = data ?? null;
				failed = !data;
			} catch {
				if (!controller.signal.aborted) failed = true;
			}
		})();
		return () => controller.abort();
	});

	// The server sends times in UTC, with or without a zone mark.
	const when = (iso: string) =>
		new Intl.DateTimeFormat(getLocale(), { dateStyle: 'medium', timeStyle: 'short' }).format(
			new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`)
		);

	async function run(
		request: () => Promise<{ data?: unknown; error?: unknown; response: Response }>
	) {
		busy = true;
		try {
			const { data, error, response } = await request();
			if (!data) toast.error(errorText(error, response));
			return data ?? null;
		} catch {
			toast.error(m.error_unknown());
			return null;
		} finally {
			busy = false;
		}
	}

	async function undo(entry: HistoryOut) {
		const photo = await run(() =>
			api.POST('/photos/{photo_id}/undo', {
				params: { path: { photo_id: photoId } },
				body: { change_id: entry.id }
			})
		);
		if (photo) {
			toast.success(m.photopage_undone());
			onphoto(photo as PhotoOut);
		}
	}

	async function undoBatch(batchId: string) {
		const done = await run(() =>
			api.POST('/changes/{batch_id}/undo', { params: { path: { batch_id: batchId } } })
		);
		if (done) {
			toast.success(m.photopage_undone());
			onreload();
		}
	}
</script>

<section class="grid gap-2" aria-labelledby="history-title">
	<h2 id="history-title" class="text-lg font-semibold">{m.photopage_history()}</h2>
	{#if failed}
		<p role="alert" class="text-sm text-destructive">{m.error_unknown()}</p>
	{:else if entries === null}
		<p class="text-sm text-muted-foreground">{m.session_loading()}</p>
	{:else if entries.length === 0}
		<p class="text-sm text-muted-foreground">{m.photopage_history_empty()}</p>
	{:else}
		<ol class="grid max-h-[32rem] gap-2 overflow-auto" data-testid="history">
			{#each entries as entry (entry.id)}
				<li class="grid gap-1 rounded-lg border p-2 text-sm" data-testid="history-entry">
					<p class="font-medium">{fieldLabel(entry.field)}</p>
					<p class="break-words">
						<span class="text-muted-foreground">
							{describeValue(entry.field, entry.old_value, albums)}
						</span>
						<span class="sr-only">{m.photopage_history_to()}</span><span aria-hidden="true">→</span>
						<span>{describeValue(entry.field, entry.new_value, albums)}</span>
					</p>
					<p class="text-xs text-muted-foreground">
						{entry.changed_by?.display_name ?? m.photopage_history_unknown_user()} · {when(
							entry.changed_at
						)}
					</p>
					{#if canUndo}
						<div class="flex flex-wrap gap-2">
							<Button variant="outline" disabled={busy} onclick={() => undo(entry)}>
								{m.photopage_undo()}
							</Button>
							{#if entry.batch_id}
								{@const batchId = entry.batch_id}
								<Button variant="outline" disabled={busy} onclick={() => undoBatch(batchId)}>
									{m.photopage_undo_batch()}
								</Button>
							{/if}
						</div>
					{/if}
				</li>
			{/each}
		</ol>
	{/if}
</section>
