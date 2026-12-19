<script lang="ts">
	import CameraIcon from '@lucide/svelte/icons/camera';
	import { Button } from '#lib/components/ui/button/index.js';
	import { addBack } from '#lib/import/addBack.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		photoId,
		version,
		onDone
	}: { photoId: string; version: number; onDone: () => void | Promise<void> } = $props();

	let input: HTMLInputElement;
	let busy = $state(false);

	async function send() {
		const file = input.files?.[0];
		if (!file) return;
		busy = true;
		await addBack(photoId, version, file);
		busy = false;
		input.value = ''; // the same file can be chosen again
		await onDone();
	}
</script>

<input
	bind:this={input}
	type="file"
	hidden
	accept="image/*,application/pdf"
	capture="environment"
	onchange={send}
/>
<Button variant="outline" class="h-11 px-3" disabled={busy} onclick={() => input.click()}>
	<CameraIcon aria-hidden="true" />
	{m.back_add()}
</Button>
