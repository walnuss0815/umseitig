<script lang="ts">
	import { ModeWatcher } from 'mode-watcher';
	import AppShell from '#lib/components/AppShell.svelte';
	import { locale } from '#lib/i18n.js';
	import { Toaster } from '#lib/components/ui/sonner/index.js';
	import './layout.css';
	import type { LayoutProps } from './$types';

	let { data, children }: LayoutProps = $props();

	$effect(() => {
		document.documentElement.lang = $locale;
	});
</script>

<ModeWatcher />
<Toaster />
{#key $locale}
	{#if data.user}
		<AppShell user={data.user}>
			{@render children()}
		</AppShell>
	{:else}
		{@render children()}
	{/if}
{/key}
