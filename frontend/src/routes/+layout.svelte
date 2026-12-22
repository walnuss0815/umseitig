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

	// A file dropped beside a drop target would make the browser open it and leave the app.
	function guardDrop(event: DragEvent) {
		if (!event.dataTransfer?.types.includes('Files')) return;
		if ((event.target as Element).closest?.('[data-drop-target]')) return;
		event.preventDefault();
		event.dataTransfer.dropEffect = 'none';
	}
</script>

<svelte:window ondragover={guardDrop} ondrop={guardDrop} />
<ModeWatcher />
<Toaster position="top-center" offset={{ top: '4rem' }} mobileOffset={{ top: '4rem' }} />
{#key $locale}
	{#if data.user}
		<AppShell user={data.user}>
			{@render children()}
		</AppShell>
	{:else}
		{@render children()}
	{/if}
{/key}
