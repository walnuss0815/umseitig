<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { goto, invalidateAll } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import OidcButton from '#lib/components/auth/OidcButton.svelte';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText, oidcErrorText, USERNAME_PATTERN } from '#lib/errors.js';
	import { languageOptions } from '#lib/i18n.js';
	import { m } from '#lib/paraglide/messages.js';
	import { getLocale } from '#lib/paraglide/runtime.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const oidcError = $derived(page.url.searchParams.get('oidc_error'));

	let username = $state('');
	let displayName = $state('');
	let password = $state('');
	let repeat = $state('');
	let language = $state(getLocale());
	let error = $state('');
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		if (password !== repeat) {
			error = m.error_password_mismatch();
			return;
		}
		busy = true;
		error = '';
		try {
			const { error: err, response } = await api.POST('/setup', {
				body: { username, display_name: displayName, password, language }
			});
			if (err !== undefined || !response.ok) {
				error = errorText(err, response);
				return;
			}
			await invalidateAll();
			await goto(resolve('/'));
		} catch {
			error = m.error_unknown();
		} finally {
			busy = false;
		}
	}
</script>

<main class="grid min-h-screen place-items-center p-4">
	<Card.Root class="w-full max-w-sm">
		<Card.Header>
			<PageTitle title={m.setup_title()} />
			<Card.Title><h1>{m.setup_title()}</h1></Card.Title>
			<Card.Description>
				{data.auth.local_login ? m.setup_intro() : m.setup_intro_oidc()}
			</Card.Description>
		</Card.Header>
		<Card.Content class="grid gap-4">
			{#if oidcError}
				<p role="alert" class="text-sm text-destructive">{oidcErrorText(oidcError)}</p>
			{/if}
			{#if data.auth.oidc_enabled}
				{#if data.auth.local_login}
					<p class="text-sm text-muted-foreground">{m.setup_oidc_hint()}</p>
				{/if}
				<OidcButton label={data.auth.button_label} next={null} />
			{/if}
			{#if data.auth.oidc_enabled && data.auth.local_login}
				<p class="text-center text-sm text-muted-foreground">{m.login_or()}</p>
			{/if}
			{#if data.auth.local_login}
				<form class="grid gap-4" onsubmit={submit}>
					<Field
						label={m.field_username()}
						bind:value={username}
						required
						hint={m.field_username_hint()}
						pattern={USERNAME_PATTERN}
						maxlength={32}
						autocomplete="username"
						autocapitalize="none"
					/>
					<Field
						label={m.field_display_name()}
						bind:value={displayName}
						required
						maxlength={100}
						autocomplete="name"
					/>
					<Field
						label={m.field_password()}
						type="password"
						bind:value={password}
						required
						minlength={8}
						autocomplete="new-password"
					/>
					<Field
						label={m.field_password_repeat()}
						type="password"
						bind:value={repeat}
						required
						autocomplete="new-password"
					/>
					<OptionSelect
						label={m.field_language()}
						options={languageOptions()}
						bind:value={language}
					/>
					{#if error}
						<p role="alert" class="text-sm text-destructive">{error}</p>
					{/if}
					<Button type="submit" disabled={busy}>{m.setup_submit()}</Button>
				</form>
			{/if}
		</Card.Content>
	</Card.Root>
</main>
