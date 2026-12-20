<script lang="ts">
	import ImageOffIcon from '@lucide/svelte/icons/image-off';

	let {
		sideId,
		editVersion,
		alt,
		class: className = ''
	}: { sideId: string; editVersion: number; alt: string; class?: string } = $props();

	const src = $derived(`/api/v1/sides/${sideId}/preview/400?v=${editVersion}`);
	// The preview may not be rendered yet (404); `failed` is per URL so a new version gets a try.
	let failed = $state<string | null>(null);
</script>

<span class="block overflow-hidden rounded-md bg-muted {className}">
	{#if src !== failed}
		<img
			{src}
			{alt}
			loading="lazy"
			decoding="async"
			class="size-full object-contain"
			onerror={() => (failed = src)}
		/>
	{:else}
		<span class="grid size-full min-h-16 place-items-center text-muted-foreground">
			<ImageOffIcon class="size-6" aria-hidden="true" />
			<span class="sr-only">{alt}</span>
		</span>
	{/if}
</span>
