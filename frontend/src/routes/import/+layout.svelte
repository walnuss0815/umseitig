<script lang="ts">
	import type { Snippet } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import NavTabs from '#lib/components/NavTabs.svelte';
	import { checkCount } from '#lib/import/cards.js';
	import { m } from '#lib/paraglide/messages.js';
	import type { LayoutProps } from './$types';

	let { data, children }: LayoutProps & { children: Snippet } = $props();

	const route = $derived(page.route.id ?? '');
	const count = $derived(checkCount(data.check));
	const tabs = $derived([
		{
			href: resolve('/import'),
			label: m.import_tab_scan(),
			// a session is opened from the scan tab
			active: route === '/import' || route.startsWith('/import/sessions')
		},
		{
			href: resolve('/import/upload'),
			label: m.import_tab_upload(),
			active: route.startsWith('/import/upload')
		},
		{
			href: resolve('/import/check'),
			label: m.import_tab_check(),
			active: route.startsWith('/import/check'),
			badge: count > 0 ? { count, text: m.import_check_open({ count }) } : null
		}
	]);
</script>

<NavTabs label={m.import_tabs()} items={tabs} />
{@render children()}
