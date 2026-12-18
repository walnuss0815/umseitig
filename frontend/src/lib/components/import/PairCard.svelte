<script lang="ts">
	import type { Snippet } from 'svelte';
	import type { PairOut } from '#lib/api/client.js';
	import SidePreview from '#lib/components/import/SidePreview.svelte';
	import { m } from '#lib/paraglide/messages.js';

	let { pair, actions }: { pair: PairOut; actions?: Snippet } = $props();
</script>

<div class="grid gap-2 rounded-lg border p-2">
	<div class="grid grid-cols-2 gap-2">
		<figure class="grid min-w-0 gap-1">
			<SidePreview
				side={pair.front}
				size="400"
				alt={m.session_pair_front({ file: pair.front.file_name })}
			/>
			<figcaption class="truncate text-xs text-muted-foreground">{pair.front.file_name}</figcaption>
		</figure>
		<figure class="grid min-w-0 gap-1">
			<SidePreview
				side={pair.back}
				size="400"
				alt={pair.back
					? m.session_pair_back({ file: pair.back.file_name })
					: m.session_back_missing()}
			/>
			<figcaption class="truncate text-xs text-muted-foreground">
				{pair.back?.file_name ?? ''}
			</figcaption>
		</figure>
	</div>
	{@render actions?.()}
</div>
