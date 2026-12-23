<script lang="ts">
	import type { Snippet } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import NavTabs from '#lib/components/NavTabs.svelte';
	import { m } from '#lib/paraglide/messages.js';

	let { children }: { children: Snippet } = $props();

	const tabs = $derived(
		[
			{ route: '/admin/users', href: resolve('/admin/users'), label: m.nav_users() },
			{ route: '/admin/targets', href: resolve('/admin/targets'), label: m.targets_title() },
			{ route: '/admin/export', href: resolve('/admin/export'), label: m.export_settings_title() },
			{ route: '/admin/ai', href: resolve('/admin/ai'), label: m.ai_title() },
			{ route: '/admin/map', href: resolve('/admin/map'), label: m.map_settings_title() },
			{ route: '/admin/signin', href: resolve('/admin/signin'), label: m.settings_signin() }
		].map((tab) => ({ ...tab, active: (page.route.id ?? '').startsWith(tab.route) }))
	);
</script>

<NavTabs label={m.admin_tabs()} items={tabs} />
{@render children()}
