<script lang="ts">
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { keysOf, type Scope } from '#lib/review/keys.js';

	let { open = $bindable(false), scope }: { open?: boolean; scope: Scope } = $props();
</script>

<Dialog.Root bind:open>
	<!-- `?` closes the help the way it opens it -->
	<Dialog.Content
		class="sm:max-w-md"
		data-testid="key-help"
		onkeydown={(event: KeyboardEvent) => {
			if (event.key !== '?') return;
			event.preventDefault();
			open = false;
		}}
	>
		<Dialog.Header>
			<Dialog.Title>{m.keys_title()}</Dialog.Title>
			<Dialog.Description>{m.keys_text()}</Dialog.Description>
		</Dialog.Header>
		<dl class="grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-2 text-sm">
			{#each keysOf(scope) as key (key.id)}
				<dt class="flex flex-wrap gap-1">
					{#each key.keys as shortcut (shortcut)}
						<kbd class="rounded border bg-muted px-1.5 py-0.5 text-xs">{shortcut}</kbd>
					{/each}
				</dt>
				<dd>{key.label()}</dd>
			{/each}
		</dl>
	</Dialog.Content>
</Dialog.Root>
