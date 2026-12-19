<script lang="ts">
	import FolderIcon from '@lucide/svelte/icons/folder';
	import type { AlbumOut } from '#lib/api/client.js';

	let {
		cover,
		alt,
		class: className = ''
	}: { cover: AlbumOut['cover']; alt: string; class?: string } = $props();

	const src = $derived(
		cover ? `/api/v1/sides/${cover.side_id}/preview/400?v=${cover.edit_version}` : null
	);
	// The preview may not be rendered yet (404); `failed` is per URL so a new version gets a try.
	let failedSrc = $state<string | null>(null);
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
			onerror={() => (failedSrc = src)}
		/>
	{:else}
		<FolderIcon class="size-8 text-muted-foreground" aria-hidden="true" />
		<span class="sr-only">{alt}</span>
	{/if}
</div>
