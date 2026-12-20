<script lang="ts">
	import { resolve } from '$app/paths';
	import TriangleAlertIcon from '@lucide/svelte/icons/triangle-alert';
	import { Button } from '#lib/components/ui/button/index.js';
	import { m } from '#lib/paraglide/messages.js';

	let { warnings, link = false }: { warnings: string[]; link?: boolean } = $props();

	const texts: Record<string, () => string> = {
		last_admin_kept: m.signin_warning_last_admin_kept
	};
</script>

{#each warnings as warning (warning)}
	<div
		role="note"
		class="grid gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm"
	>
		<p class="flex gap-2">
			<TriangleAlertIcon aria-hidden="true" class="mt-0.5 size-4 shrink-0 text-destructive" />
			<span>{texts[warning]?.() ?? warning}</span>
		</p>
		{#if link}
			<Button variant="outline" href={resolve('/settings/signin')} class="justify-self-start">
				{m.signin_warning_link()}
			</Button>
		{/if}
	</div>
{/each}
