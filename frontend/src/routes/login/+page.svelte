<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { goto, invalidateAll } from '$app/navigation';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { api } from '#lib/api/client.js';
	import OidcButton from '#lib/components/auth/OidcButton.svelte';
	import Field from '#lib/components/Field.svelte';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as Card from '#lib/components/ui/card/index.js';
	import { errorText, oidcErrorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const oidcError = $derived(page.url.searchParams.get('oidc_error'));

	let username = $state('');
	let password = $state('');
	let error = $state('');
	let busy = $state(false);

	async function submit(event: SubmitEvent) {
		event.preventDefault();
		busy = true;
		error = '';
		try {
			const { error: err, response } = await api.POST('/auth/login', {
				body: { username, password }
			});
			if (err !== undefined || !response.ok) {
				error = errorText(err, response);
				return;
			}
			// Only same-origin paths are followed, so `next` cannot redirect off-site.
			const next = page.url.searchParams.get('next') ?? '';
			await invalidateAll();
			// eslint-disable-next-line svelte/no-navigation-without-resolve
			await goto(next.startsWith('/') && !next.startsWith('//') ? next : resolve('/'));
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
			<PageTitle title={m.login_title()} />
			<Card.Title><h1>{m.login_title()}</h1></Card.Title>
		</Card.Header>
		<Card.Content class="grid gap-4">
			{#if oidcError}
				<p role="alert" class="text-sm text-destructive">{oidcErrorText(oidcError)}</p>
			{/if}
			{#if data.auth.oidc_enabled}
				<OidcButton label={data.auth.button_label} next={page.url.searchParams.get('next')} />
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
						autocomplete="username"
						autocapitalize="none"
					/>
					<Field
						label={m.field_password()}
						type="password"
						bind:value={password}
						required
						autocomplete="current-password"
					/>
					{#if error}
						<p role="alert" class="text-sm text-destructive">{error}</p>
					{/if}
					<Button type="submit" disabled={busy}>{m.login_submit()}</Button>
				</form>
			{:else}
				<p class="text-sm text-muted-foreground">{m.login_oidc_only()}</p>
			{/if}
		</Card.Content>
	</Card.Root>
</main>
