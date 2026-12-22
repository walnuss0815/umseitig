<script lang="ts">
	import { api, type ExportPreviewOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { momentText, tagText } from '#lib/export/preview.js';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';

	// What an export of the photo would write, read-only. It is fetched when the panel is opened and
	// again when the photo changes while it is open.
	let { photoId, version }: { photoId: string; version: number } = $props();

	let open = $state(false);
	let preview = $state<ExportPreviewOut | null>(null);
	let failed = $state(false);
	let attempt = $state(0);

	$effect(() => {
		if (!open) return;
		void version;
		void attempt;
		const id = photoId;
		const controller = new AbortController();
		void (async () => {
			try {
				const { data } = await api.GET('/photos/{photo_id}/export-preview', {
					params: { path: { photo_id: id } },
					signal: controller.signal
				});
				if (controller.signal.aborted) return;
				preview = data ?? preview;
				failed = !data;
			} catch {
				if (!controller.signal.aborted) failed = true;
			}
		})();
		return () => controller.abort();
	});

	const immich = $derived(preview?.targets.filter((target) => target.type === 'immich') ?? []);
</script>

<details
	class="rounded-lg border p-3"
	data-testid="export-preview"
	ontoggle={(event) => (open = event.currentTarget.open)}
>
	<summary
		class="min-h-11 cursor-pointer rounded-md py-2 text-lg font-semibold focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
	>
		{m.export_preview_title()}
	</summary>
	<div class="grid gap-4 pt-2">
		{#if failed}
			<div class="flex flex-wrap items-center gap-2">
				<p role="alert" class="text-sm text-destructive">{m.export_preview_failed()}</p>
				<Button variant="outline" onclick={() => attempt++}>{m.export_retry()}</Button>
			</div>
		{/if}
		{#if preview === null}
			{#if !failed}<p class="text-sm text-muted-foreground">{m.session_loading()}</p>{/if}
		{:else}
			<section class="grid gap-2" aria-labelledby="{photoId}-preview-tags">
				<h3 id="{photoId}-preview-tags" class="font-medium">{m.export_preview_tags()}</h3>
				<dl class="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
					{#each preview.tags as { tag, value }, index (index)}
						<dt class="font-mono text-xs break-words text-muted-foreground">{tag}</dt>
						<dd class="break-words whitespace-pre-wrap">{tagText(value)}</dd>
					{/each}
				</dl>
			</section>
			{#if immich.length > 0}
				<section class="grid gap-2" aria-labelledby="{photoId}-preview-immich">
					<h3 id="{photoId}-preview-immich" class="font-medium">{m.export_preview_immich()}</h3>
					{#each immich as target (target.id)}
						<dl class="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
							<dt class="text-muted-foreground">{target.name}</dt>
							<dd class="break-words">
								{target.file_created_at
									? momentText(target.file_created_at, getLocale())
									: m.photopage_none()}
								·
								{target.file_modified_at
									? momentText(target.file_modified_at, getLocale())
									: m.photopage_none()}
							</dd>
							{#if target.extra_keywords.length > 0}
								<dt class="text-muted-foreground">{m.export_preview_keywords()}</dt>
								<dd class="break-words">{target.extra_keywords.join(', ')}</dd>
							{/if}
						</dl>
					{/each}
				</section>
			{/if}
			<section class="grid gap-2" aria-labelledby="{photoId}-preview-files">
				<h3 id="{photoId}-preview-files" class="font-medium">{m.export_preview_files()}</h3>
				{#if preview.targets.length === 0}
					<p class="text-sm text-muted-foreground">{m.export_preview_no_targets()}</p>
				{:else}
					<dl class="grid grid-cols-[minmax(0,auto)_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
						{#each preview.targets as target (target.id)}
							<dt class="text-muted-foreground">{target.name}</dt>
							<dd class="break-words">
								{target.folder ? `${target.folder}/` : ''}{target.file_name}
							</dd>
						{/each}
					</dl>
					<p class="text-sm text-muted-foreground">{m.export_preview_number_note()}</p>
				{/if}
			</section>
		{/if}
	</div>
</details>
