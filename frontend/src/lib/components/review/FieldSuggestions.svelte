<script lang="ts">
	import type { AlbumDetail, PhotoOut, SuggestionOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import {
		candidatesOf,
		candidateText,
		currentText,
		fieldLabel,
		keptName,
		originalText,
		sourceText,
		valueText
	} from '#lib/review/format.js';

	// The open suggestions of one field of the photo page, each with accept and ignore. What a model
	// read is shown as text only.
	let {
		items,
		photo,
		busy,
		keyOf,
		onaccept,
		onignore
	}: {
		items: SuggestionOut[];
		photo: PhotoOut;
		busy: boolean;
		// the number key that accepts a suggestion, if it has one
		keyOf?: (suggestion: SuggestionOut) => number | undefined;
		onaccept: (suggestion: SuggestionOut, value?: unknown) => void;
		onignore: (suggestion: SuggestionOut) => void;
	} = $props();

	const none: AlbumDetail | null = null;
</script>

{#each items as suggestion (suggestion.id)}
	{@const current = currentText(suggestion, photo, none)}
	{@const original = originalText(suggestion)}
	{@const n = keyOf?.(suggestion)}
	{@const kept = keptName(suggestion, photo, none)}
	<div
		class="grid gap-2 rounded-lg border border-primary/50 p-2 text-sm"
		data-testid="field-suggestion"
		data-field={suggestion.field}
	>
		<p class="font-medium">
			{#if n}
				<kbd
					class="inline-grid size-6 place-items-center rounded border bg-muted text-xs"
					aria-hidden="true"
				>
					{n}
				</kbd>
			{/if}
			<span class="rounded bg-primary px-1.5 py-0.5 text-xs text-primary-foreground">
				{m.review_badge()}
			</span>
			{fieldLabel(suggestion.field)}
		</p>
		<p class="break-words whitespace-pre-wrap" data-testid="field-suggestion-value">
			{valueText(suggestion)}
		</p>
		<p class="text-muted-foreground">
			{m.review_source({ source: sourceText(suggestion) })}
			{#if original}· {m.review_original({ text: original })}{/if}
		</p>
		{#if kept}
			<p class="text-muted-foreground">{m.review_adds_coordinates({ name: kept })}</p>
		{:else if suggestion.over_confirmed && current}
			<p class="rounded-md border border-amber-500 p-2">
				{m.review_over_confirmed({ value: current })}
			</p>
		{/if}
		<div class="flex flex-wrap gap-2">
			<Button
				disabled={busy}
				onclick={() => onaccept(suggestion)}
				aria-label={m.review_accept_field({ field: fieldLabel(suggestion.field) })}
				aria-keyshortcuts={n ? String(n) : undefined}
				data-testid="field-accept"
			>
				{m.review_accept()}
			</Button>
			{#each candidatesOf(suggestion) as candidate (`${candidate.source ?? 'geonames'}:${candidate.place_id}`)}
				<Button
					variant="outline"
					disabled={busy}
					onclick={() =>
						onaccept(suggestion, {
							source: candidate.source ?? 'geonames',
							place_id: candidate.place_id
						})}
				>
					{m.review_use_place({ place: candidateText(candidate) })}
				</Button>
			{/each}
			<Button
				variant="outline"
				disabled={busy}
				onclick={() => onignore(suggestion)}
				aria-label={m.review_ignore_field({ field: fieldLabel(suggestion.field) })}
				data-testid="field-ignore"
			>
				{m.review_ignore()}
			</Button>
		</div>
	</div>
{/each}
