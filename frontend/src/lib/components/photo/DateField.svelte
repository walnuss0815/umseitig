<script lang="ts">
	import type { ParsedDate } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { dateErrorText, describeDate, formatDate, isoDay } from '#lib/photos/dates.js';
	import { readDate } from '#lib/photos/dateReading.svelte.js';

	let {
		value = $bindable(),
		albumId,
		stored,
		readonly = false,
		rejected = $bindable(false),
		offer = $bindable<string | null>(null),
		offerKey
	}: {
		value: string;
		albumId: string | null;
		// the reading saved with the photo, shown while the text is the saved one
		stored: ParsedDate | null;
		readonly?: boolean;
		rejected?: boolean;
		// the day the field offers as a button, null when there is none
		offer?: string | null;
		// the number key that picks the offer
		offerKey?: number;
	} = $props();

	const id = $props.id();

	const savedText = $derived(stored?.text.trim() ?? null);
	const asked = readDate(
		() => value,
		() => albumId,
		(text) => text === savedText
	);

	const result = $derived(
		stored && value.trim() !== '' && value.trim() === savedText ? stored : asked.result
	);
	const error = $derived(result?.error ?? null);
	const refused = $derived(
		error === 'invalid_date' ||
			error === 'future' ||
			error === 'unrecognised' ||
			error === 'part_of_day_needs_day'
	);
	$effect(() => {
		rejected = refused;
	});
	const offered = $derived(
		result && error === 'no_year' && result.suggestion && !readonly
			? isoDay(result.suggestion)
			: null
	);
	$effect(() => {
		offer = offered;
	});
</script>

<div class="grid gap-2">
	<Label for={id}>{m.photopage_field_date()}</Label>
	<Input
		{id}
		bind:value
		{readonly}
		aria-invalid={refused}
		aria-describedby="{id}-hint"
		placeholder={m.photopage_date_placeholder()}
	/>
	<div id="{id}-hint" class="grid gap-2 text-sm" aria-live="polite" data-testid="date-hint">
		{#if result && !error}
			<p class="text-muted-foreground">{describeDate(result)}</p>
		{:else if result && error === 'no_year'}
			<p class="text-muted-foreground">{dateErrorText(error)}</p>
			{#if result.suggestion && !readonly}
				{@const suggestion = result.suggestion}
				<div>
					<Button
						variant="outline"
						aria-keyshortcuts={offerKey ? String(offerKey) : undefined}
						onclick={() => (value = isoDay(suggestion))}
					>
						{#if offerKey}
							<kbd
								class="inline-grid size-6 place-items-center rounded border bg-muted text-xs"
								aria-hidden="true"
							>
								{offerKey}
							</kbd>
						{/if}
						{m.photopage_date_use({ date: formatDate(suggestion, 'day') })}
					</Button>
				</div>
			{/if}
		{:else if result && error}
			<p class="text-destructive">{dateErrorText(error)}</p>
		{/if}
	</div>
</div>
