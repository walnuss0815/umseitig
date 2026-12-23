<script lang="ts">
	import { tick } from 'svelte';
	import type { AlbumDetail, PhotoOut, SuggestionOut } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import DateField from '#lib/components/photo/DateField.svelte';
	import PlaceField from '#lib/components/places/PlaceField.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { Textarea } from '#lib/components/ui/textarea/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import {
		agrees,
		candidatesOf,
		candidateText,
		currentText,
		editedValue,
		editStart,
		fieldLabel,
		keptName,
		originalText,
		placeStart,
		rotationDelta,
		sourceText,
		valueText,
		type PlaceEdit
	} from '#lib/review/format.js';

	let {
		suggestion,
		n,
		photo,
		album,
		albumId,
		busy,
		onaccept,
		onignore
	}: {
		suggestion: SuggestionOut;
		// the number key that accepts it
		n: number | null;
		photo: PhotoOut | null;
		album: AlbumDetail | null;
		// the album a typed date is read against
		albumId: string | null;
		busy: boolean;
		onaccept: (value?: unknown) => void;
		onignore: () => void;
	} = $props();

	const id = $props.id();
	const candidates = $derived(candidatesOf(suggestion));
	const original = $derived(originalText(suggestion));
	const current = $derived(currentText(suggestion, photo, album));
	// a lookup or model match of the saved name only adds coordinates: nothing is overwritten
	const kept = $derived(keptName(suggestion, photo, album));
	const keyOf = (c: { source?: string; place_id: number | string }) =>
		`${c.source ?? 'geonames'}:${c.place_id}`;
	const side = $derived(
		suggestion.field === 'rotation' && photo
			? photo.front?.id === suggestion.side_id
				? photo.front
				: photo.back
			: null
	);

	// a rotation suggestion shows the side turned by what it would change
	const turn = $derived(
		side
			? rotationDelta(side.rotation, Number((suggestion.value as { rotation?: number }).rotation))
			: 0
	);

	let editing = $state(false);
	let text = $state('');
	let place = $state<PlaceEdit>({ name: '', latitude: '', longitude: '' });
	// the key of the place the person picked among the candidates; '' keeps the name as it was read
	let choice = $state('');
	let rejected = $state(false);
	let empty = $state(false);
	let root = $state<HTMLElement>();
	let editButton = $state<HTMLElement | null>(null);

	const ROTATIONS = ['0', '90', '180', '270'].map((value) => ({ value, label: `${value}°` }));

	export async function edit() {
		text = editStart(suggestion);
		place = placeStart(suggestion);
		empty = false;
		editing = true;
		await tick();
		root
			?.querySelector<HTMLElement>('[data-edit] input, [data-edit] textarea, [data-edit] button')
			?.focus();
	}

	async function cancel() {
		editing = false;
		await tick();
		editButton?.focus();
	}

	export function accept() {
		if (busy) return;
		if (!editing) {
			const picked = candidates.find((c) => keyOf(c) === choice);
			onaccept(
				picked ? { source: picked.source ?? 'geonames', place_id: picked.place_id } : undefined
			);
			return;
		}
		const value = editedValue(suggestion, text, place);
		empty = value === null || (typeof value === 'number' && Number.isNaN(value));
		if (empty || rejected) return;
		onaccept(value);
	}

	export function ignore() {
		if (!busy) onignore();
	}

	function keydown(event: KeyboardEvent) {
		if (event.key === 'Escape' && editing) {
			event.stopPropagation();
			void cancel();
		}
	}
</script>

<!-- Escape closes the edit and must not leave the review: it is handled where the edit field is -->
<!-- svelte-ignore a11y_no_noninteractive_element_interactions -->
<li
	bind:this={root}
	class="grid gap-1 rounded-lg border p-2"
	data-testid="suggestion"
	data-field={suggestion.field}
	data-suggestion={suggestion.id}
	onkeydown={keydown}
>
	<div class="grid gap-1">
		<div class="flex flex-wrap items-baseline gap-x-2">
			<h3 class="flex items-baseline gap-2 text-sm font-medium">
				{#if n !== null}
					<kbd
						class="inline-grid size-6 place-items-center rounded border bg-muted text-xs"
						aria-hidden="true"
					>
						{n}
					</kbd>
				{/if}
				{fieldLabel(suggestion.field)}
				{#if side}
					<span class="text-muted-foreground">
						({side === photo?.front ? m.review_side_front() : m.review_side_back()})
					</span>
				{/if}
			</h3>
			<p class="min-w-0 text-base break-words whitespace-pre-wrap" data-testid="suggestion-value">
				{valueText(suggestion)}
			</p>
		</div>
		{#if side}
			<div
				class="grid size-24 place-items-center overflow-hidden rounded border bg-muted"
				data-testid="rotation-preview"
				data-turn={turn}
			>
				<img
					src="/api/v1/sides/{side.id}/preview/400?v={side.edit_version}"
					alt={m.review_rotation_alt()}
					class="max-h-24 max-w-24"
					style:transform="rotate({turn}deg)"
				/>
			</div>
		{/if}
		<p class="text-xs text-muted-foreground">
			{m.review_source({ source: sourceText(suggestion) })}
			{#if agrees(suggestion)}· {m.review_agree()}{/if}
		</p>
		{#if original}
			<p class="text-sm break-words whitespace-pre-wrap text-muted-foreground">
				{m.review_original({ text: original })}
			</p>
		{/if}
		{#if kept}
			<p class="text-sm break-words text-muted-foreground" data-testid="adds-coordinates">
				{m.review_adds_coordinates({ name: kept })}
			</p>
		{:else if current}
			<p
				class="text-sm break-words {suggestion.over_confirmed
					? 'rounded-md border border-amber-500 p-2'
					: 'text-muted-foreground'}"
				data-testid={suggestion.over_confirmed ? 'over-confirmed' : 'current-value'}
			>
				{suggestion.over_confirmed
					? m.review_over_confirmed({ value: current })
					: m.review_current({ value: current })}
			</p>
		{/if}
	</div>

	{#if candidates.length > 0 && !editing}
		<fieldset class="grid gap-1" data-testid="candidates">
			<legend class="mb-1 text-sm font-medium">{m.review_place_choice()}</legend>
			<label class="flex min-h-11 items-center gap-2 text-sm md:min-h-8">
				<input
					type="radio"
					class="size-5 shrink-0"
					name="place-{id}"
					value=""
					bind:group={choice}
				/>
				<span class="break-words">{m.review_place_as_read({ name: valueText(suggestion) })}</span>
			</label>
			{#each candidates as candidate (keyOf(candidate))}
				<label class="flex min-h-11 items-center gap-2 text-sm md:min-h-8">
					<input
						type="radio"
						class="size-5 shrink-0"
						name="place-{id}"
						value={keyOf(candidate)}
						bind:group={choice}
					/>
					<span class="break-words">{candidateText(candidate)}</span>
				</label>
			{/each}
		</fieldset>
	{/if}

	{#if editing}
		<div class="grid gap-2" data-edit>
			{#if suggestion.field === 'date'}
				<DateField bind:value={text} {albumId} stored={null} bind:rejected />
			{:else if suggestion.field === 'place'}
				<PlaceField
					bind:name={place.name}
					bind:latitude={place.latitude}
					bind:longitude={place.longitude}
					nameLabel={m.photopage_place_name()}
					latitudeLabel={m.photopage_latitude()}
					longitudeLabel={m.photopage_longitude()}
					canCreate
				/>
			{:else if suggestion.field === 'rotation'}
				<OptionSelect label={m.review_field_rotation()} options={ROTATIONS} bind:value={text} />
			{:else if suggestion.field === 'period'}
				<Field label={fieldLabel('period')} bind:value={text} />
			{:else}
				<div class="grid gap-2">
					<Label for="{id}-text">{fieldLabel(suggestion.field)}</Label>
					<Textarea id="{id}-text" bind:value={text} />
				</div>
			{/if}
			{#if empty}
				<p role="alert" class="text-sm text-destructive">{m.review_edit_empty()}</p>
			{/if}
		</div>
	{/if}

	<div class="flex flex-wrap gap-2">
		<Button
			disabled={busy || (editing && rejected)}
			onclick={accept}
			aria-keyshortcuts={n === null ? undefined : String(n)}
			aria-label={editing
				? m.review_save_edit_field({ field: fieldLabel(suggestion.field) })
				: m.review_accept_field({ field: fieldLabel(suggestion.field) })}
			data-testid="accept"
		>
			{editing ? m.review_save_edit() : m.review_accept()}
		</Button>
		{#if editing}
			<Button variant="outline" onclick={cancel}>{m.review_cancel_edit()}</Button>
		{:else}
			<Button
				bind:ref={editButton}
				variant="outline"
				disabled={busy}
				onclick={edit}
				aria-label={m.review_edit_field({ field: fieldLabel(suggestion.field) })}
				data-testid="edit"
			>
				{m.review_edit()}
			</Button>
			<Button
				variant="outline"
				disabled={busy}
				onclick={ignore}
				aria-label={m.review_ignore_field({ field: fieldLabel(suggestion.field) })}
				data-testid="ignore"
			>
				{m.review_ignore()}
			</Button>
		{/if}
	</div>
</li>
