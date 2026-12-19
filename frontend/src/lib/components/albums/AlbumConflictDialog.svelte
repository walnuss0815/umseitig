<script lang="ts">
	import type { Difference } from '#lib/albums/form.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		rows,
		onmine,
		ontheirs,
		oncancel
	}: { rows: Difference[]; onmine: () => void; ontheirs: () => void; oncancel: () => void } =
		$props();

	const LABELS: Record<Difference['key'], () => string> = {
		name: m.album_name,
		description: m.album_description,
		period_text: m.album_period,
		place: m.album_place,
		notes: m.album_notes,
		cover: m.album_cover
	};
	const COVERS: Record<string, () => string> = {
		auto: m.album_cover_auto,
		envelope: m.album_cover_envelope,
		photo: m.album_cover_photo
	};
	const show = (row: Difference, value: string) =>
		(row.key === 'cover' ? COVERS[value]?.() : value) || m.album_conflict_empty();
</script>

<Dialog.Root open onOpenChange={(open) => !open && oncancel()}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.album_conflict_title()}</Dialog.Title>
			<Dialog.Description>{m.album_conflict_text()}</Dialog.Description>
		</Dialog.Header>
		<dl class="grid max-h-80 gap-3 overflow-y-auto text-sm">
			{#each rows as row (row.key)}
				<div class="grid gap-1 rounded-md border p-2">
					<dt class="font-medium">{LABELS[row.key]()}</dt>
					<dd class="break-words">
						<span class="text-muted-foreground">{m.album_conflict_theirs()}:</span>
						{show(row, row.theirs)}
					</dd>
					<dd class="break-words">
						<span class="text-muted-foreground">{m.album_conflict_mine()}:</span>
						{show(row, row.mine)}
					</dd>
				</div>
			{/each}
		</dl>
		<Dialog.Footer>
			<Button variant="outline" onclick={ontheirs}>{m.album_conflict_take_theirs()}</Button>
			<Button onclick={onmine}>{m.album_conflict_keep_mine()}</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>
