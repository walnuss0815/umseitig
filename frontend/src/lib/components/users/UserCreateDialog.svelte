<script lang="ts">
	import { api } from '#lib/api/client.js';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Dialog from '#lib/components/ui/dialog/index.js';
	import { errorText, USERNAME_PATTERN } from '#lib/errors.js';
	import { languageOptions } from '#lib/i18n.js';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import { roleOptions } from './roles.js';

	let { onclose, onsaved }: { onclose: () => void; onsaved: () => void } = $props();

	let username = $state('');
	let displayName = $state('');
	let email = $state('');
	let role = $state('viewer');
	let language = $state(getLocale());
	let password = $state('');
	let error = $state('');

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		try {
			const { error: err, response } = await api.POST('/users', {
				body: {
					username,
					display_name: displayName,
					email: email || null,
					role: role as 'admin' | 'editor' | 'viewer',
					language,
					password
				}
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
			<Dialog.Title>{m.users_create()}</Dialog.Title>
		</Dialog.Header>
		<form class="grid gap-4" onsubmit={submit}>
			<Field
				label={m.field_username()}
				bind:value={username}
				required
				hint={m.field_username_hint()}
				pattern={USERNAME_PATTERN}
				maxlength={32}
				autocomplete="off"
				autocapitalize="none"
			/>
			<Field label={m.field_display_name()} bind:value={displayName} required maxlength={100} />
			<Field label={m.field_email()} type="email" bind:value={email} autocomplete="off" />
			<OptionSelect label={m.field_role()} options={roleOptions()} bind:value={role} />
			<OptionSelect label={m.field_language()} options={languageOptions()} bind:value={language} />
			<Field
				label={m.field_password()}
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
				<Button type="submit">{m.create()}</Button>
			</Dialog.Footer>
		</form>
	</Dialog.Content>
</Dialog.Root>
