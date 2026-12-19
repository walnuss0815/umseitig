<script lang="ts" module>
	export type Row = { field: string; label: string; mine: string; theirs: string };
</script>

<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		rows,
		busy,
		onkeep,
		ontake,
		oncancel
	}: {
		rows: Row[] | null;
		busy: boolean;
		onkeep: () => void;
		ontake: () => void;
		oncancel: () => void;
	} = $props();
</script>

<Dialog.Root open={rows !== null} onOpenChange={(open) => !open && oncancel()}>
	<Dialog.Content class="sm:max-w-lg" data-testid="conflict">
		<Dialog.Header>
			<Dialog.Title>{m.photopage_conflict_title()}</Dialog.Title>
			<Dialog.Description>{m.photopage_conflict_text()}</Dialog.Description>
		</Dialog.Header>
		<ul class="grid max-h-[50vh] gap-3 overflow-auto">
			{#each rows ?? [] as row (row.field)}
				<li class="grid gap-1 rounded-lg border p-2" data-testid="conflict-{row.field}">
					<p class="font-medium">{row.label}</p>
					<dl class="grid gap-1 text-sm">
						<div>
							<dt class="text-muted-foreground">{m.photopage_conflict_mine()}</dt>
							<dd class="break-words whitespace-pre-wrap" data-testid="conflict-mine">
								{row.mine}
							</dd>
						</div>
						<div>
							<dt class="text-muted-foreground">{m.photopage_conflict_theirs()}</dt>
							<dd class="break-words whitespace-pre-wrap" data-testid="conflict-theirs">
								{row.theirs}
							</dd>
						</div>
					</dl>
				</li>
			{/each}
		</ul>
		<Dialog.Footer>
			<Button variant="outline" disabled={busy} onclick={ontake}>
				{m.photopage_conflict_take()}
			</Button>
			<Button disabled={busy} onclick={onkeep}>{m.photopage_conflict_keep()}</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>
