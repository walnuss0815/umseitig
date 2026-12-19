<script lang="ts">
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
	import LoaderIcon from '@lucide/svelte/icons/loader-circle';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { PATIENT_DELAYS, waitForPreview } from '#lib/previewPending.js';

	let {
		sideId,
		editVersion,
		alt,
		testid
	}: { sideId: string; editVersion: number; alt: string; testid: string } = $props();

	const url = (id: string, version: number) => `/api/v1/sides/${id}/preview/2048?v=${version}`;

	// The version on screen. A new edit version shows only when its render exists, until then the
	// old picture stays, marked as updating.
	let shown = $state<{ id: string; version: number } | null>(null);
	let failed = $state(false);
	let zoomed = $state(false);

	$effect(() => {
		const id = sideId;
		const version = editVersion;
		const controller = new AbortController();
		failed = false;
		void waitForPreview(url(id, version), controller.signal, PATIENT_DELAYS).then((ready) => {
			if (controller.signal.aborted) return;
			if (ready) shown = { id, version };
			else failed = true;
		});
		return () => controller.abort();
	});

	const current = $derived(shown?.id === sideId ? shown : null);
	const pending = $derived(current?.version !== editVersion && !failed);
</script>

<div class="relative overflow-hidden rounded-lg border bg-muted">
	{#if current}
		<button
			type="button"
			class="block w-full cursor-zoom-in focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
			aria-label={m.photopage_zoom({ side: alt })}
			onclick={() => (zoomed = true)}
		>
			<img
				src={url(current.id, current.version)}
				{alt}
				data-testid={testid}
				data-version={current.version}
				class="mx-auto max-h-[75vh] w-auto max-w-full object-contain {pending ? 'opacity-50' : ''}"
			/>
		</button>
	{:else}
		<div
			class="grid min-h-48 place-items-center gap-1 p-4 text-center text-sm text-muted-foreground"
			data-testid={testid}
		>
			<span class="grid place-items-center gap-1">
				{#if failed}
					<ImageOffIcon class="size-6" aria-hidden="true" />
					{m.photopage_preview_failed()}
				{:else}
					<LoaderIcon class="size-6 animate-spin" aria-hidden="true" />
					{m.preview_pending()}
				{/if}
			</span>
		</div>
	{/if}
	{#if current && pending}
		<p
			role="status"
			data-testid="{testid}-pending"
			class="absolute inset-x-2 top-2 flex items-center justify-center gap-2 rounded-md bg-background/90 p-2 text-sm"
		>
			<LoaderIcon class="size-4 animate-spin" aria-hidden="true" />
			{m.photopage_preview_updating()}
		</p>
	{/if}
	{#if current && failed}
		<p
			role="alert"
			class="absolute inset-x-2 top-2 rounded-md bg-background/90 p-2 text-center text-sm text-destructive"
		>
			{m.photopage_preview_failed()}
		</p>
	{/if}
</div>

{#if current}
	<Dialog.Root bind:open={zoomed}>
		<Dialog.Content class="max-w-[calc(100%-1rem)] sm:max-w-[calc(100%-4rem)]">
			<Dialog.Header>
				<Dialog.Title>{alt}</Dialog.Title>
				<Dialog.Description>{m.photopage_zoom_hint()}</Dialog.Description>
			</Dialog.Header>
			<div class="max-h-[75vh] overflow-auto rounded-md border">
				<img
					src={url(current.id, current.version)}
					{alt}
					data-testid="{testid}-full"
					class="max-w-none"
				/>
			</div>
		</Dialog.Content>
	</Dialog.Root>
{/if}
