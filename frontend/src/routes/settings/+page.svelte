<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { api } from '#lib/api/client.js';
	import AuthWarnings from '#lib/components/auth/AuthWarnings.svelte';
	import Field from '#lib/components/Field.svelte';
	import OptionSelect from '#lib/components/OptionSelect.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText } from '#lib/errors.js';
	import { languageOptions } from '#lib/i18n.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const user = $derived(data.user);

	let displayName = $derived(user?.display_name ?? '');
	// Shown in the select; set back to the saved language when saving fails.
	let language = $derived(user?.language);
	let email = $derived(user?.email ?? '');
	let profileStatus = $state('');
	let profileError = $state('');

	let current = $state('');
	let next = $state('');
	let repeat = $state('');
	let passwordStatus = $state('');
	let passwordError = $state('');

	async function saveProfile(event: SubmitEvent) {
		event.preventDefault();
		profileStatus = profileError = '';
		try {
			const { error, response } = await api.PATCH('/users/me', {
				body: { display_name: displayName, email: email || null }
			});
			if (!response.ok) {
				profileError = errorText(error, response);
				return;
			}
			await invalidateAll();
			profileStatus = m.saved();
		} catch {
			profileError = m.error_unknown();
		}
	}

	async function changeLanguage(next: string) {
		profileError = '';
		try {
			const { error, response } = await api.PATCH('/users/me', {
				body: { language: next as 'de' | 'en' }
			});
			if (!response.ok) {
				profileError = errorText(error, response);
				language = user?.language;
				return;
			}
			// The root layout applies the new language when it reloads the user.
			await invalidateAll();
		} catch {
			profileError = m.error_unknown();
			language = user?.language;
		}
	}

	async function changePassword(event: SubmitEvent) {
		event.preventDefault();
		passwordStatus = passwordError = '';
		if (next !== repeat) {
			passwordError = m.error_password_mismatch();
			return;
		}
		try {
			const { error, response } = await api.POST('/users/me/password', {
				body: { current_password: current, new_password: next }
			});
			if (!response.ok) {
				passwordError = errorText(error, response);
				return;
			}
			current = next = repeat = '';
			passwordStatus = m.saved();
		} catch {
			passwordError = m.error_unknown();
		}
	}
</script>

<div class="mx-auto grid max-w-xl gap-4 p-4">
	<h1 class="text-xl font-semibold">{m.settings_title()}</h1>

	<AuthWarnings warnings={data.warnings} link />

	<Card.Root>
		<Card.Header><Card.Title><h2>{m.settings_profile()}</h2></Card.Title></Card.Header>
		<Card.Content>
			<form class="grid gap-4" onsubmit={saveProfile}>
				<Field label={m.field_display_name()} bind:value={displayName} required maxlength={100} />
				<Field label={m.field_email()} type="email" bind:value={email} autocomplete="email" />
				<OptionSelect
					label={m.field_language()}
					options={languageOptions()}
					bind:value={language}
					onchange={changeLanguage}
				/>
				{#if profileError}
					<p role="alert" class="text-sm text-destructive">{profileError}</p>
				{/if}
				{#if profileStatus}
					<p role="status" class="text-sm">{profileStatus}</p>
				{/if}
				<Button type="submit" class="justify-self-start">{m.save()}</Button>
			</form>
		</Card.Content>
	</Card.Root>

	<!-- an OIDC user has no password, and the server refuses a change while local login is off -->
	{#if !user?.oidc && data.localLogin}
		<Card.Root>
			<Card.Header><Card.Title><h2>{m.settings_password()}</h2></Card.Title></Card.Header>
			<Card.Content>
				<form class="grid gap-4" onsubmit={changePassword}>
					<Field
						label={m.field_current_password()}
						type="password"
						bind:value={current}
						required
						autocomplete="current-password"
					/>
					<Field
						label={m.field_new_password()}
						type="password"
						bind:value={next}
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
					{#if passwordError}
						<p role="alert" class="text-sm text-destructive">{passwordError}</p>
					{/if}
					{#if passwordStatus}
						<p role="status" class="text-sm">{passwordStatus}</p>
					{/if}
					<Button type="submit" class="justify-self-start">{m.settings_password_submit()}</Button>
				</form>
			</Card.Content>
		</Card.Root>
	{/if}

	{#if user?.role === 'admin' || user?.role === 'editor'}
		<Button variant="outline" href={resolve('/settings/tags')} class="justify-self-start">
			{m.tags_title()}
		</Button>
	{/if}
	{#if user?.role === 'admin'}
		<Button variant="outline" href={resolve('/settings/users')} class="justify-self-start">
			{m.nav_users()}
		</Button>
		<Button variant="outline" href={resolve('/settings/signin')} class="justify-self-start">
			{m.settings_signin()}
		</Button>
		<Button variant="outline" href={resolve('/settings/targets')} class="justify-self-start">
			{m.targets_title()}
		</Button>
		<Button variant="outline" href={resolve('/settings/export')} class="justify-self-start">
			{m.export_settings_title()}
		</Button>
		<Button variant="outline" href={resolve('/settings/ai')} class="min-w-11 justify-self-start">
			{m.ai_title()}
		</Button>
	{/if}
	<Button variant="outline" href={resolve('/about')} class="min-w-11 justify-self-start">
		{m.about_title()}
	</Button>
</div>
