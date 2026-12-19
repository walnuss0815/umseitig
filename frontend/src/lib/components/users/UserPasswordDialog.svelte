<script lang="ts">
	import { api, type UserOut } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';

	let { user, onclose, onsaved }: { user: UserOut; onclose: () => void; onsaved: () => void } =
		$props();

	let password = $state('');
	let error = $state('');

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		try {
			const { error: err, response } = await api.POST('/users/{user_id}/password', {
				params: { path: { user_id: user.id } },
				body: { new_password: password }
			});
			if (!response.ok) {
				error = errorText(err, response);
				return;
			}
		} catch {
			error = m.error_unknown();
			return;
		}
		onsaved();
	}
</script>

<Dialog.Root open onOpenChange={(open) => !open && onclose()}>
	<Dialog.Content>
		<Dialog.Header>
			<Dialog.Title>{m.users_reset_password()}: {user.username}</Dialog.Title>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field
				label={m.field_new_password()}
				type="password"
				bind:value={password}
				required
				minlength={8}
				autocomplete="new-password"
			/>
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit">{m.reset()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
