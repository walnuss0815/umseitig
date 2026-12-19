<script lang="ts">
	import FolderIcon from '@lucide/svelte/icons/folder';
	import type { AlbumOut } from '#lib/api/client.js';
	import { waitForPreview } from '#lib/previewPending.js';

	// `alt` is empty where the name stands right next to the picture.
	let {
		cover,
		alt,
		class: className = ''
	}: { cover: AlbumOut['cover']; alt: string; class?: string } = $props();

	const preview = $derived(
		cover ? `/api/v1/sides/${cover.side_id}/preview/400?v=${cover.edit_version}` : null
	);
	// A preview that is not rendered yet answers 404: the cover asks again and then loads the
	// picture under a URL of its own, as the grid's tiles do.
	let renders = $state(0);
	const src = $derived(preview && (renders ? `${preview}&r=${renders}` : preview));
	// `failed` is per URL so a new version gets a try.
	let failedSrc = $state<string | null>(null);
	let abort: AbortController | undefined;
	$effect(() => () => abort?.abort());

	function failed() {
		failedSrc = src;
		const url = preview;
		if (!url) return;
		abort?.abort();
		abort = new AbortController();
		void waitForPreview(url, abort.signal).then((ready) => {
			if (ready && url === preview) renders++;
		});
	}
</script>

<div
	class="grid aspect-[4/3] place-items-center overflow-hidden rounded-md bg-muted {className}"
	data-testid="album-cover"
>
	{#if src && src !== failedSrc}
		<img
			{src}
			{alt}
			loading="lazy"
			decoding="async"
			class="size-full object-contain"
			onerror={failed}
		/>
	{:else}
		<FolderIcon class="size-8 text-muted-foreground" aria-hidden="true" />
		{#if alt}<span class="sr-only">{alt}</span>{/if}
	{/if}
</div>
