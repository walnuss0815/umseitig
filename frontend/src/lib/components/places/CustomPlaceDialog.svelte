<script lang="ts">
	import { untrack } from 'svelte';
	import {
		api,
		type CustomPlaceOut,
		type CustomPlaceSaved,
		type OldPlace
	} from '#lib/api/client.js';
	import AreaField from '#lib/components/AreaField.svelte';
	import Field from '#lib/components/Field.svelte';
	import MapPickButton from '#lib/components/places/MapPickButton.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { parseCoordinate, placeProblem } from '#lib/photos/fields.js';
	import type { PickedPoint } from '#lib/places/mapSettings.js';

	// Creates a custom place, or edits `place`. `old` is what the place was before an edit: the
	// photos that use it are changed from that.
	let {
		open = $bindable(),
		place,
		name: initialName = '',
		latitude: initialLatitude = '',
		longitude: initialLongitude = '',
		onsaved
	}: {
		open: boolean;
		place?: CustomPlaceOut;
		name?: string;
		latitude?: string;
		longitude?: string;
		onsaved: (saved: CustomPlaceSaved | CustomPlaceOut, old?: OldPlace) => void;
	} = $props();

	let name = $state('');
	let aliases = $state('');
	let latitude = $state('');
	let longitude = $state('');
	let version = $state(0);
	let base: OldPlace | null = null;
	let error = $state('');
	let busy = $state(false);

	$effect(() => {
		if (!open) return;
		untrack(() => {
			name = place?.name ?? initialName;
			aliases = place?.aliases.join('\n') ?? '';
			latitude = place ? String(place.latitude) : initialLatitude;
			longitude = place ? String(place.longitude) : initialLongitude;
			version = place?.version ?? 0;
			base = place
				? { name: place.name, latitude: place.latitude, longitude: place.longitude }
				: null;
			error = '';
		});
	});

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (busy) return;
		if (placeProblem(latitude, longitude) !== null) {
			error = m.bulk_place_range();
			return;
		}
		const body = {
			name: name.trim(),
			aliases: aliases
				.split('\n')
				.map((line) => line.trim())
				.filter(Boolean),
			latitude: parseCoordinate(latitude) ?? 0,
			longitude: parseCoordinate(longitude) ?? 0
		};
		busy = true;
		error = '';
		try {
			if (place && base) {
				const {
					data,
					error: err,
					response
				} = await api.PATCH('/custom-places/{place_id}', {
					params: { path: { place_id: place.id } },
					body: { ...body, version }
				});
				if (data) {
					open = false;
					onsaved(data, base);
					return;
				}
				// somebody saved first: edit on top of their version, and apply from what it was
				const current = (err as { current?: CustomPlaceOut } | undefined)?.current;
				if (response.status === 409 && current) {
					version = current.version;
					base = { name: current.name, latitude: current.latitude, longitude: current.longitude };
				}
				error = errorText(err, response);
			} else {
				const { data, error: err, response } = await api.POST('/custom-places', { body });
				if (data) {
					open = false;
					onsaved(data);
					return;
				}
				error = errorText(err, response);
			}
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<Dialog.Root bind:open>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>
				{place ? m.places_edit_title({ name: place.name }) : m.places_new()}
			</Dialog.Title>
			<Dialog.Description>{m.places_intro()}</Dialog.Description>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field
				label={m.places_name()}
				bind:value={name}
				required
				pattern=".*\S.*"
				maxlength={200}
				autocomplete="off"
			/>
			<AreaField label={m.places_aliases()} bind:value={aliases} aria-describedby="aliases-hint" />
			<p id="aliases-hint" class="-mt-2 text-sm text-muted-foreground">{m.places_aliases_hint()}</p>
			<div class="grid grid-cols-2 gap-2">
				<Field
					label={m.photopage_latitude()}
					bind:value={latitude}
					required
					inputmode="decimal"
					autocomplete="off"
				/>
				<Field
					label={m.photopage_longitude()}
					bind:value={longitude}
					required
					inputmode="decimal"
					autocomplete="off"
				/>
			</div>
			<!-- a search result must not rename the place: only the point is taken -->
			<MapPickButton
				{latitude}
				{longitude}
				{name}
				onuse={(point: PickedPoint) => ({ latitude, longitude } = point)}
			/>
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={() => (open = false)}>{m.cancel()}</Button>
				<Button type="submit" disabled={busy}>{m.save()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
