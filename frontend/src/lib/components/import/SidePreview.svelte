<script lang="ts">
	import ImageOffIcon from '@lucide/svelte/icons/image-off';
	import type { SideOut } from '#lib/api/client.js';
	import { m } from '#lib/paraglide/messages.js';

	let { side, size, alt }: { side: SideOut | null; size: '400' | '2048'; alt: string } = $props();

	const src = $derived(
		side === null ? null : size === '400' ? side.preview_400 : side.preview_2048
	);
	// The preview file may not exist yet (404); `failed` is per URL so a later URL gets a new try.
	let failedSrc = $state<string | null>(null);
</script>

<div class="aspect-[3/2] overflow-hidden rounded-md border bg-muted">
	{#if src && src !== failedSrc}
		<img
			{src}
			{alt}
			loading="lazy"
			class="size-full object-contain"
			onerror={() => (failedSrc = src)}
		/>
	{:else}
		<div
			role="img"
			aria-label={alt}
			class="grid size-full place-items-center gap-1 p-2 text-center text-xs text-muted-foreground"
		>
			<span class="grid place-items-center gap-1">
				<ImageOffIcon class="size-6" aria-hidden="true" />
				{side === null ? m.session_back_missing() : m.preview_pending()}
			</span>
		</div>
	{/if}
</div>
