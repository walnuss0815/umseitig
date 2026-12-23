<script lang="ts">
	import MapPicker from '#lib/components/places/MapPicker.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PickedPoint } from '#lib/places/mapSettings.js';

	// "Pick on map": the map picker in a dialog of its own, opened fresh each time.
	let {
		latitude,
		longitude,
		name,
		onuse
	}: {
		latitude: string;
		longitude: string;
		name: string;
		onuse: (point: PickedPoint) => void;
	} = $props();

	let open = $state(false);
</script>

<Button type="button" variant="outline" class="justify-self-start" onclick={() => (open = true)}>
	{m.map_pick()}
</Button>

<Dialog.Root bind:open>
	<Dialog.Content class="max-h-[calc(100dvh-2rem)] overflow-y-auto sm:max-w-lg">
		<Dialog.Header>
			<Dialog.Title>{m.map_pick()}</Dialog.Title>
			<Dialog.Description>{m.map_picker_text()}</Dialog.Description>
		</Dialog.Header>
		<MapPicker
			{latitude}
			{longitude}
			{name}
			onuse={(point: PickedPoint) => {
				open = false;
				onuse(point);
			}}
		/>
	</Dialog.Content>
</Dialog.Root>
