<script lang="ts">
	import { goto } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { api } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';

	let { onclose }: { onclose: () => void } = $props();

	let name = $state('');
	let error = $state('');
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = '';
		try {
			const {
				data,
				error: err,
				response
			} = await api.POST('/albums', {
				body: { name: name.trim() }
			});
			if (!data) {
				error = errorText(err, response);
				return;
			}
			await goto(resolve('/albums/[id]', { id: data.id }));
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<Dialog.Root open onOpenChange={(open) => !open && onclose()}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.album_create()}</Dialog.Title>
			<Dialog.Description>{m.album_create_text()}</Dialog.Description>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field
				label={m.album_name()}
				bind:value={name}
				required
				pattern=".*\S.*"
				maxlength={200}
				autocomplete="off"
			/>
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit" disabled={busy}>{m.album_create_submit()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
