<script lang="ts">
	import CameraIcon from '@lucide/svelte/icons/camera';
	import { toast } from 'svelte-sonner';
	import { api } from '#lib/api/client.js';
	import { toFormData } from '#lib/api/form.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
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
		try {
			const { error, response } = await api.POST('/photos/{photo_id}/back', {
				params: { path: { photo_id: photoId } },
				body: { file: file as unknown as string, version },
				bodySerializer: toFormData
			});
			if (error) {
				toast.error(
					response.status === 422 ? m.error_back_unreadable() : errorText(error, response)
				);
			} else {
				toast.success(m.back_added());
			}
		} catch {
			toast.error(m.error_unknown());
		} finally {
			busy = false;
			input.value = ''; // the same file can be chosen again
		}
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
