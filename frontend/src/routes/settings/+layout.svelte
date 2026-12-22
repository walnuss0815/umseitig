<script lang="ts">
	import type { Snippet } from 'svelte';
	import { resolve } from '$app/paths';
	import NavTabs from '#lib/components/NavTabs.svelte';
	import { m } from '#lib/paraglide/messages.js';

	let { children }: { children: Snippet } = $props();
</script>

<NavTabs
	label={m.settings_tabs()}
	items={[{ href: resolve('/settings'), label: m.settings_account(), active: true }]}
/>
{@render children()}
