<script lang="ts">
	import { invalidateAll } from '$app/navigation';
	import { resolve } from '$app/paths';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import { api, type AuthWarning } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import { errorText } from '#lib/errors.js';
	import { m } from '#lib/paraglide/messages.js';

	let { warnings, link = false }: { warnings: AuthWarning[]; link?: boolean } = $props();

	let error = $state('');

	const text = (warning: AuthWarning) =>
		warning.code === 'last_admin_kept'
			? m.signin_warning_last_admin_kept({ user: warning.user })
			: warning.code;

	async function dismiss() {
		error = '';
		try {
			const { error: err, response } = await api.DELETE(
				'/settings/auth/warnings/last_admin_kept',
				{}
			);
			if (!response.ok) {
				error = errorText(err, response);
				return;
			}
			await invalidateAll();
		} catch {
			error = m.error_unknown();
		}
	}
</script>

{#each warnings as warning (warning.code)}
	<div
		role="note"
		class="grid gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm"
	>
		<p class="flex gap-2">
			<TriangleAlertIcon aria-hidden="true" class="mt-0.5 size-4 shrink-0 text-destructive" />
			<span>{text(warning)}</span>
		</p>
		{#if error}
			<p role="alert" class="text-destructive">{error}</p>
		{/if}
		<div class="flex flex-wrap gap-2">
			{#if link}
				<Button variant="outline" href={resolve('/settings/signin')}>
					{m.signin_warning_link()}
				</Button>
			{/if}
			<Button variant="outline" onclick={dismiss}>{m.signin_warning_dismiss()}</Button>
		</div>
	</div>
{/each}
