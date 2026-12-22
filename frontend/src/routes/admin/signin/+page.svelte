<script lang="ts">
	import PageTitle from '#lib/components/PageTitle.svelte';
	import { invalidate } from '$app/navigation';
	import AuthWarnings from '#lib/components/auth/AuthWarnings.svelte';
	import ConfirmDialog from '#lib/components/ConfirmDialog.svelte';
	import * as Card from '#lib/components/ui/card/index.js';
	import { Label } from '#lib/components/ui/label/index.js';
	import { Switch } from '#lib/components/ui/switch/index.js';
	import { api } from '#lib/api/client.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { PageProps } from './$types';

	let { data }: PageProps = $props();
	const settings = $derived(data.settings);

	const RECOVERY = 'docker compose exec umseitig umseitig admin enable-local-login';

	let confirming = $state(false);
	let error = $state('');

	async function apply(local_login: boolean) {
		confirming = false;
		error = '';
		try {
			const { error: err, response } = await api.PUT('/settings/auth', { body: { local_login } });
			if (!response.ok) {
				error = errorText(err, response);
				return;
			}
			await invalidate('app:signin');
		} catch {
			error = m.error_unknown();
		}
	}

	function request(next: boolean) {
		if (next) void apply(true);
		else {
			error = '';
			confirming = true;
		}
	}
</script>

<div class="mx-auto grid max-w-xl gap-4 p-4">
	<PageTitle title={m.signin_title()} />
	<h1 class="text-xl font-semibold">{m.signin_title()}</h1>

	{#if !settings}
		<p role="alert" class="text-sm text-destructive">{m.signin_load_failed()}</p>
	{:else}
		<AuthWarnings warnings={settings.warnings} />

		<Card.Root>
			<Card.Header><Card.Title><h2>{m.signin_oidc_title()}</h2></Card.Title></Card.Header>
			<Card.Content class="grid gap-3 text-sm">
				{#if settings.oidc_enabled}
					<dl class="grid gap-3">
						<div>
							<dt class="text-muted-foreground">{m.signin_issuer()}</dt>
							<dd class="font-medium break-all">{settings.issuer}</dd>
						</div>
						<div>
							<dt class="text-muted-foreground">{m.signin_button_label()}</dt>
							<dd class="font-medium">{data.buttonLabel || m.login_oidc()}</dd>
						</div>
					</dl>
					<p class="text-muted-foreground">{m.signin_oidc_env()}</p>
				{:else}
					<p>{m.signin_oidc_off()}</p>
				{/if}
			</Card.Content>
		</Card.Root>

		<Card.Root>
			<Card.Header><Card.Title><h2>{m.signin_local_title()}</h2></Card.Title></Card.Header>
			<Card.Content class="grid gap-4">
				<div class="flex items-center gap-2">
					<Switch
						id="local-login"
						disabled={!settings.oidc_enabled}
						aria-describedby="local-login-rules"
						bind:checked={() => settings.local_login, request}
					/>
					<!-- the whole row is tappable: 44 px high on phones -->
					<Label for="local-login" class="min-h-11 flex-1">{m.signin_local_switch()}</Label>
				</div>
				{#if error}
					<p role="alert" class="text-sm text-destructive">{error}</p>
				{/if}
				<ul id="local-login-rules" class="list-disc space-y-1 pl-5 text-sm text-muted-foreground">
					<li>{m.signin_rule_session()}</li>
					<li>{m.signin_rule_effect()}</li>
					<li>
						{m.signin_rule_recovery()}
						<code
							class="mt-1 block rounded bg-muted p-2 font-mono text-xs break-all text-foreground"
						>
							{RECOVERY}
						</code>
					</li>
				</ul>
				{#if settings.oidc_enabled && settings.local_login && !settings.can_disable}
					<p class="text-sm">{m.signin_not_oidc_session()}</p>
				{/if}
			</Card.Content>
		</Card.Root>
	{/if}
</div>

<ConfirmDialog
	open={confirming}
	title={m.signin_confirm_title()}
	description={m.signin_confirm_description()}
	confirm={m.signin_confirm_action()}
	destructive
	onconfirm={() => apply(false)}
	oncancel={() => (confirming = false)}
/>
