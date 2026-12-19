<script lang="ts">
	import CameraIcon from '@lucide/svelte/icons/camera';
	import { Button } from '#lib/components/ui/button/index.js';
	import { addBack } from '#lib/import/addBack.js';
	import { m } from '#lib/paraglide/messages.js';

	let {
		photoId,
		version,
		busy = false,
		onDone
	}: {
		photoId: string;
		version: number;
		busy?: boolean; // the page is running an action
		onDone: () => void | Promise<void>;
	} = $props();

	let input: HTMLInputElement;
	let sending = $state(false);

	async function send() {
		const file = input.files?.[0];
		if (!file) return;
		sending = true;
		await addBack(photoId, version, file);
		sending = false;
		input.value = ''; // the same file can be chosen again
		await onDone();
	}
</script>

<input bind:this={input} type="file" hidden accept="image/*,application/pdf" onchange={send} />
<Button variant="outline" class="px-3" disabled={busy || sending} onclick={() => input.click()}>
	<CameraIcon aria-hidden="true" />
	{m.back_add()}
</Button>
