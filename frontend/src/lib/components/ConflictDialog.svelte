<script lang="ts" module>
	export type Row = { key: string; label: string; mine: string; theirs: string };
</script>

<script lang="ts">
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		title,
		text,
		rows,
		busy,
		onkeep,
		ontake,
		oncancel
	}: {
		title: string;
		text: string;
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
			<Dialog.Title>{title}</Dialog.Title>
			<Dialog.Description>{text}</Dialog.Description>
		</Dialog.Header>
		<ul class="grid max-h-[50vh] gap-3 overflow-auto">
			{#each rows ?? [] as row (row.key)}
				<li class="grid gap-1 rounded-lg border p-2" data-testid="conflict-{row.key}">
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
