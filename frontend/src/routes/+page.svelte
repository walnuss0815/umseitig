<script lang="ts">
	import ImageIcon from '@lucide/svelte/icons/image';
	import { m } from '#lib/paraglide/messages.js';
</script>

<div class="p-4">
	<h1 class="mb-4 text-xl font-semibold">{m.photos_title()}</h1>
	<div
		class="grid place-items-center gap-2 rounded-lg border border-dashed p-8 text-center text-muted-foreground"
	>
		<ImageIcon class="size-8" aria-hidden="true" />
		<p>{m.photos_empty()}</p>
	</div>
</div>
