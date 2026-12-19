<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PhotoBulk } from '#lib/photos/bulk.svelte.js';
	import type { PhotoList } from '#lib/photos/list.svelte.js';

	let { bulk, list }: { bulk: PhotoBulk; list: PhotoList } = $props();

	// The changed photos that are on screen show up as thumbnails; the others are not loaded.
	const shown = $derived(list.items.filter((photo) => bulk.conflict?.includes(photo.id)));
</script>

<Dialog.Root open={bulk.conflict !== null} onOpenChange={(open) => !open && (bulk.conflict = null)}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.conflict_title()}</Dialog.Title>
			<Dialog.Description>
				{m.conflict_text({ count: bulk.conflict?.length ?? 0 })}
			</Dialog.Description>
		</Dialog.Header>
		<ul class="grid max-h-60 grid-cols-4 gap-2 overflow-y-auto">
			{#each shown.slice(0, 40) as photo (photo.id)}
				<li>
					<img
						src="/api/v1/sides/{photo.front_side_id}/preview/400?v={photo.front_edit_version}"
						alt=""
						class="aspect-square w-full rounded bg-muted object-contain"
					/>
				</li>
			{/each}
		</ul>
		<Dialog.Footer>
			<Button variant="outline" onclick={() => (bulk.conflict = null)}>{m.cancel()}</Button>
			<Button onclick={() => bulk.reload()}>{m.conflict_reload()}</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>
