<script lang="ts">
	import type { PhotoOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import {
		conflictFields,
		fieldLabel,
		fieldText,
		type Choice,
		type MergeField
	} from '#lib/duplicates/merge.js';
	import { m } from '#lib/paraglide/messages.js';
	import Thumb from '#lib/components/Thumb.svelte';

	let {
		keeper,
		other,
		keeperName,
		otherName,
		busy,
		onconfirm,
		oncancel
	}: {
		keeper: PhotoOut;
		other: PhotoOut;
		// "Left photo" / "Right photo"
		keeperName: string;
		otherName: string;
		busy: boolean;
		onconfirm: (picks: Partial<Record<MergeField, Choice>>) => void;
		oncancel: () => void;
	} = $props();

	const fields = $derived(conflictFields(keeper, other));
	// the keeper's value stays unless another one is picked
	let picks = $state<Partial<Record<MergeField, Choice>>>({});
	const none = $derived(m.photopage_none());
</script>

<Dialog.Root open onOpenChange={(open) => !open && oncancel()}>
	<Dialog.Content class="max-h-[calc(100dvh-2rem)] overflow-auto sm:max-w-lg" data-testid="merge">
		<Dialog.Header>
			<Dialog.Title>{m.duplicates_merge_title({ side: keeperName })}</Dialog.Title>
			<Dialog.Description>{m.duplicates_merge_text({ side: keeperName })}</Dialog.Description>
		</Dialog.Header>

		{#if fields.length > 0}
			<p class="text-sm font-medium">{m.duplicates_merge_choose()}</p>
			{#each fields as field (field)}
				<fieldset class="grid gap-1 rounded-lg border p-2" data-testid="choice-{field}">
					<legend class="px-1 text-sm font-medium">{fieldLabel(field)}</legend>
					{#each [{ choice: 'keep', photo: keeper, name: keeperName }, { choice: 'other', photo: other, name: otherName }] as const as option (option.choice)}
						<label class="flex min-h-11 items-start gap-2 py-1 text-sm">
							<input
								type="radio"
								class="mt-0.5 size-5 shrink-0"
								name="choice-{field}"
								value={option.choice}
								checked={(picks[field] ?? 'keep') === option.choice}
								onchange={() => (picks[field] = option.choice)}
							/>
							{#if field === 'back' && option.photo.back}
								<span class="grid min-w-0 gap-1">
									<span>{option.name}</span>
									<Thumb
										sideId={option.photo.back.id}
										editVersion={option.photo.back.edit_version}
										alt={m.duplicates_back_alt({ side: option.name })}
										class="h-20 w-32"
									/>
								</span>
							{:else}
								<span class="min-w-0 break-words whitespace-pre-wrap">
									{m.duplicates_merge_other({
										side: option.name,
										value: field === 'back' ? none : fieldText(option.photo, field) || none
									})}
								</span>
							{/if}
						</label>
					{/each}
				</fieldset>
			{/each}
		{/if}

		<ul class="grid list-disc gap-1 pl-5 text-sm text-muted-foreground">
			<li>{m.duplicates_merge_note_trash()}</li>
			{#if fields.includes('back')}
				<li data-testid="note-back">{m.duplicates_merge_note_back()}</li>
			{/if}
			<li>{m.duplicates_merge_note_exported()}</li>
		</ul>

		<Dialog.Footer>
			<Button variant="outline" onclick={oncancel}>{m.check_cancel()}</Button>
			<Button disabled={busy} onclick={() => onconfirm($state.snapshot(picks))}>
				{m.duplicates_merge()}
			</Button>
		</Dialog.Footer>
	</Dialog.Content>
</Dialog.Root>
