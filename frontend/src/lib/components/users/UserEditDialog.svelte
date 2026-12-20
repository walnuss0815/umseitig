<script lang="ts">
	import { api, type UserOut } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { Switch } from '#lib/components/ui/switch/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import { roleOptions } from './roles.js';

	let { user, onclose, onsaved }: { user: UserOut; onclose: () => void; onsaved: () => void } =
		$props();

	let displayName = $derived(user.display_name);
	let role = $derived(user.role);
	let disabled = $derived(user.disabled);
	let error = $state('');

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		try {
			const { error: err, response } = await api.PATCH('/users/{user_id}', {
				params: { path: { user_id: user.id } },
				body: { display_name: displayName, role: role as 'admin' | 'editor' | 'viewer', disabled }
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
			<Dialog.Title>{m.users_edit()}: {user.username}</Dialog.Title>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field label={m.field_display_name()} bind:value={displayName} required maxlength={100} />
			<OptionSelect label={m.field_role()} options={roleOptions()} bind:value={role} />
			{#if user.oidc}
				<p class="text-sm text-muted-foreground">{m.users_oidc_hint()}</p>
			{/if}
			<div class="flex items-center gap-2">
				<Switch id="user-disabled" bind:checked={disabled} />
				<!-- the whole row is tappable: 44 px high on phones -->
				<Label for="user-disabled" class="min-h-11 flex-1">{m.field_disabled()}</Label>
			</div>
			{#if error}
				<p role="alert" class="text-sm text-destructive">{error}</p>
			{/if}
			<Dialog.Footer>
				<Button type="button" variant="outline" onclick={onclose}>{m.cancel()}</Button>
				<Button type="submit">{m.save()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
