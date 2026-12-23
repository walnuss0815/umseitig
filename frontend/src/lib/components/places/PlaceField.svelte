<script lang="ts">
	import { Combobox } from 'bits-ui';
	import { onDestroy } from 'svelte';
	import type { CustomPlaceOut, CustomPlaceSaved } from '#lib/api/client.js';
	import CustomPlaceDialog from '#lib/components/places/CustomPlaceDialog.svelte';
	import MapPickButton from '#lib/components/places/MapPickButton.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import { Input } from '#lib/components/ui/input/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import { parsePair, placeProblem } from '#lib/photos/fields.js';
	import { saveAlias } from '#lib/places/alias.js';
	import { createLookup } from '#lib/places/lookup.svelte.js';
	import type { PickedPoint } from '#lib/places/mapSettings.js';
	import { pick } from '#lib/places/pick.js';
	import { candidateText } from '#lib/review/format.js';

	// The place name with its matches, and the coordinates. A match only adds coordinates to the
	// typed name; a pasted pair of coordinates fills both coordinate fields.
	let {
		name = $bindable(),
		latitude = $bindable(),
		longitude = $bindable(),
		nameLabel,
		latitudeLabel,
		longitudeLabel,
		ids,
		readonly = false,
		canCreate = false
	}: {
		name: string;
		latitude: string;
		longitude: string;
		nameLabel: string;
		latitudeLabel: string;
		longitudeLabel: string;
		ids?: { name: string; latitude: string; longitude: string; problem?: string };
		readonly?: boolean;
		// editors may add the typed name as a custom place
		canCreate?: boolean;
	} = $props();

	const uid = $props.id();
	const nameId = $derived(ids?.name ?? `${uid}-name`);
	const latitudeId = $derived(ids?.latitude ?? `${uid}-latitude`);
	const longitudeId = $derived(ids?.longitude ?? `${uid}-longitude`);
	const problemId = $derived(ids?.problem ?? `${uid}-problem`);
	const warningId = `${uid}-warning`;

	const problem = $derived(placeProblem(latitude, longitude));
	const unplaced = $derived(
		!readonly && name.trim() !== '' && !latitude.trim() && !longitude.trim()
	);

	const lookup = createLookup();
	onDestroy(() => lookup.clear());
	// empty while a search for the text now in the field is pending
	const found = $derived(readonly ? [] : lookup.matchesFor(name));
	const keyOf = (c: { source?: string; place_id: number | string }) =>
		`${c.source ?? 'geonames'}:${c.place_id}`;

	const CREATE = 'create';
	// not for a name that already is one (the server folds case and apostrophes)
	const creatable = $derived(
		canCreate &&
			!readonly &&
			lookup.answered(name) &&
			!found.some((c) => c.source === 'custom' && c.match === 'exact')
	);
	// open when matches arrive for the focused field; closing it stays until the matches change
	let open = $derived((found.length > 0 || creatable) && document.activeElement?.id === nameId);
	let selected = $state('');
	let creating = $state(false);
	let alias = $state<{ placeId: string; placeName: string; typed: string } | null>(null);
	// bits-ui highlights the first match as soon as the list opens and Enter would pick it; Enter
	// counts as a pick only after a navigation key moved through the list. The first ArrowDown or
	// ArrowUp keeps the highlighted first match (it would move to the second or wrap to the last).
	let navigated = false;
	// Home and End move the text caret, not the highlight: they are no navigation
	const MOVES = ['ArrowDown', 'ArrowUp', 'PageDown', 'PageUp'];

	function keydown(event: KeyboardEvent, next: (event: KeyboardEvent) => void) {
		// an input method that is composing owns its keys
		if (event.isComposing) return next(event);
		if (event.key === 'Enter' && !navigated) {
			open = false;
			return;
		}
		if (MOVES.includes(event.key)) {
			const first = !navigated;
			navigated = true;
			if (
				first &&
				(event.key === 'ArrowDown' || event.key === 'ArrowUp') &&
				open &&
				document.querySelector('[role="option"][data-highlighted]')
			) {
				event.preventDefault();
				return;
			}
		}
		next(event);
	}

	function choose(value: string) {
		selected = '';
		navigated = false;
		if (value === CREATE) {
			creating = true;
			return;
		}
		const candidate = found.find((c) => keyOf(c) === value);
		if (!candidate) return;
		const picked = pick(name, candidate);
		name = picked.name;
		latitude = picked.latitude;
		longitude = picked.longitude;
		alias = picked.alias;
		lookup.clear();
	}

	function created(saved: CustomPlaceOut) {
		name = saved.name;
		latitude = String(saved.latitude);
		longitude = String(saved.longitude);
		alias = null;
		lookup.clear();
	}

	function used(point: PickedPoint) {
		({ name, latitude, longitude } = point);
		alias = null;
		lookup.clear();
	}

	function paste(event: ClipboardEvent) {
		if (readonly) return;
		const pair = parsePair(event.clipboardData?.getData('text') ?? '');
		if (!pair) return;
		event.preventDefault();
		latitude = String(pair.latitude);
		longitude = String(pair.longitude);
	}
</script>

<div class="grid gap-2">
	<div class="grid gap-2">
		<Label for={nameId}>{nameLabel}</Label>
		{#if readonly}
			<Input id={nameId} value={name} readonly />
		{:else}
			<Combobox.Root type="single" bind:value={selected} bind:open onValueChange={choose}>
				<Combobox.Input id={nameId} autocomplete="off">
					{#snippet child({ props })}
						<Input
							{...props}
							value={name}
							maxlength={200}
							aria-describedby={unplaced ? warningId : undefined}
							onkeydown={(event: KeyboardEvent) =>
								keydown(event, (props as { onkeydown: (event: KeyboardEvent) => void }).onkeydown)}
							oninput={(event: Event & { currentTarget: HTMLInputElement }) => {
								(props as { oninput: (event: Event) => void }).oninput(event);
								navigated = false;
								alias = null;
								name = event.currentTarget.value;
								lookup.input(name);
							}}
						/>
					{/snippet}
				</Combobox.Input>
				<Combobox.Portal>
					<Combobox.Content
						sideOffset={4}
						class="z-50 max-h-72 w-(--bits-combobox-anchor-width) min-w-36 overflow-y-auto rounded-lg bg-popover p-1 text-popover-foreground shadow-md ring-1 ring-foreground/10"
					>
						<Combobox.Viewport>
							<Combobox.Group>
								<Combobox.GroupHeading class="px-2 py-1.5 text-xs text-muted-foreground">
									{m.place_field_matches()}
								</Combobox.GroupHeading>
								{#each found as candidate (keyOf(candidate))}
									<Combobox.Item
										value={keyOf(candidate)}
										label={candidateText(candidate)}
										class="flex min-h-11 w-full cursor-default items-center gap-2 rounded-md py-1 pr-2 pl-2 text-sm outline-hidden select-none data-highlighted:bg-accent data-highlighted:text-accent-foreground md:min-h-8"
									>
										<span class="min-w-0 flex-1 break-words">{candidateText(candidate)}</span>
									</Combobox.Item>
								{/each}
								{#if creatable}
									<Combobox.Item
										value={CREATE}
										label={m.places_create_typed({ name: name.trim() })}
										class="flex min-h-11 w-full cursor-default items-center gap-2 rounded-md py-1 pr-2 pl-2 text-sm outline-hidden select-none data-highlighted:bg-accent data-highlighted:text-accent-foreground md:min-h-8"
									>
										<span class="min-w-0 flex-1 break-words">
											{m.places_create_typed({ name: name.trim() })}
										</span>
									</Combobox.Item>
								{/if}
							</Combobox.Group>
						</Combobox.Viewport>
					</Combobox.Content>
				</Combobox.Portal>
			</Combobox.Root>
		{/if}
		{#if alias}
			{@const offer = alias}
			<Button
				type="button"
				variant="outline"
				class="h-auto min-h-11 justify-start whitespace-normal md:min-h-8"
				onclick={async () => {
					if (await saveAlias(offer)) alias = null;
				}}
			>
				{m.places_remember_alias({ typed: offer.typed, place: offer.placeName })}
			</Button>
		{/if}
		{#if unplaced}
			<p id={warningId} class="text-sm text-muted-foreground">{m.place_no_coordinates()}</p>
		{/if}
	</div>
	<div class="grid grid-cols-2 gap-2">
		<div class="grid gap-2">
			<Label for={latitudeId}>{latitudeLabel}</Label>
			<Input
				id={latitudeId}
				inputmode="decimal"
				bind:value={latitude}
				{readonly}
				onpaste={paste}
				aria-invalid={problem !== null}
				aria-describedby={problem ? problemId : undefined}
			/>
		</div>
		<div class="grid gap-2">
			<Label for={longitudeId}>{longitudeLabel}</Label>
			<Input
				id={longitudeId}
				inputmode="decimal"
				bind:value={longitude}
				{readonly}
				onpaste={paste}
				aria-invalid={problem !== null}
				aria-describedby={problem ? problemId : undefined}
			/>
		</div>
	</div>
	{#if problem}
		<p id={problemId} role="alert" class="text-sm text-destructive">
			{problem === 'pair' ? m.bulk_place_pair() : m.bulk_place_range()}
		</p>
	{/if}
	{#if !readonly}
		<MapPickButton {latitude} {longitude} {name} onuse={used} />
	{/if}
</div>

{#if canCreate && !readonly}
	<CustomPlaceDialog
		bind:open={creating}
		name={name.trim()}
		{latitude}
		{longitude}
		onsaved={(saved: CustomPlaceSaved | CustomPlaceOut) =>
			created('place' in saved ? saved.place : saved)}
	/>
{/if}
