<script lang="ts">
	import { untrack } from 'svelte';
	import { api, type TagOut } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { tagRenameText } from '#lib/plurals.js';

	let { tag, onclose, onsaved }: { tag: TagOut; onclose: () => void; onsaved: () => void } =
		$props();

	// mounted once per rename, so the name it starts from is the one to keep
	let name = $state(untrack(() => tag.name));
	let error = $state('');
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = '';
		try {
			const { error: err, response } = await api.PATCH('/tags/{tag_id}', {
				params: { path: { tag_id: tag.id } },
				body: { name: name.trim() }
			});
			if (!response.ok) {
				error = errorText(err, response);
				return;
			}
			onsaved();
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
			<Dialog.Title>{m.tags_rename_title({ name: tag.name })}</Dialog.Title>
			<Dialog.Description>{tagRenameText(tag.photo_count)}</Dialog.Description>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field
				label={m.tag_name()}
				bind:value={name}
				required
				pattern=".*\S.*"
				maxlength={100}
				autocomplete="off"
			/>
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit" disabled={busy}>{m.save()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
