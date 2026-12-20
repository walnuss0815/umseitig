<script lang="ts">
	import type { Snippet } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import { setMode, userPrefersMode } from 'mode-watcher';
	import CircleUserIcon from '@lucide/svelte/icons/circle-user';
	import CopyIcon from '@lucide/svelte/icons/copy';
	import FolderIcon from '@lucide/svelte/icons/folder';
	import ImageIcon from '@lucide/svelte/icons/image';
	import LogOutIcon from '@lucide/svelte/icons/log-out';
	import MonitorIcon from '@lucide/svelte/icons/monitor';
	import MoonIcon from '@lucide/svelte/icons/moon';
	import ScanIcon from '@lucide/svelte/icons/scan-line';
	import SendIcon from '@lucide/svelte/icons/send';
	import SettingsIcon from '@lucide/svelte/icons/settings';
	import SunIcon from '@lucide/svelte/icons/sun';
	import TrashIcon from '@lucide/svelte/icons/trash-2';
	import { api, type UserOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.js';
	import { duplicates, refreshOpenCount } from '#lib/duplicates/count.svelte.js';
	import { m } from '#lib/paraglide/messages.js';

	let { user, children }: { user: UserOut; children: Snippet } = $props();

	// the phone nav grows when a label wraps; what sits above it follows
	let navHeight = $state(64);

	const editor = $derived(user.role === 'admin' || user.role === 'editor');
	const nav = $derived([
		{ route: '/', href: resolve('/'), label: () => m.nav_photos(), icon: ImageIcon },
		{ route: '/albums', href: resolve('/albums'), label: () => m.nav_albums(), icon: FolderIcon },
		...(editor
			? [
					{
						route: '/import',
						href: resolve('/import'),
						label: () => m.nav_import(),
						icon: ScanIcon
					},
					{
						route: '/exports',
						href: resolve('/exports'),
						label: () => m.nav_exports(),
						icon: SendIcon
					},
					{
						route: '/duplicates',
						href: resolve('/duplicates'),
						label: () => m.nav_duplicates(),
						icon: CopyIcon,
						badge: () => duplicates.open
					},
					{ route: '/trash', href: resolve('/trash'), label: () => m.nav_trash(), icon: TrashIcon }
				]
			: []),
		{
			route: '/settings',
			href: resolve('/settings'),
			label: () => m.nav_settings(),
			icon: SettingsIcon
		}
	]);
	const themes = [
		{ value: 'light', label: () => m.theme_light(), icon: SunIcon },
		{ value: 'dark', label: () => m.theme_dark(), icon: MoonIcon },
		{ value: 'system', label: () => m.theme_system(), icon: MonitorIcon }
	];

	// The pairs waiting for a decision change in the background: asked again on every page change.
	// The duplicates page knows the number itself.
	$effect(() => {
		if (editor && !(page.route.id ?? '').startsWith('/duplicates')) void refreshOpenCount();
	});

	// The route id has no base path, so this holds under a sub-path too.
	function isActive(route: string) {
		const id = page.route.id ?? '';
		// the photo pages and the review belong to Photos
		return route === '/'
			? id === '/' || id.startsWith('/photos') || id.startsWith('/review')
			: id.startsWith(route);
	}

	async function logout() {
		try {
			await api.POST('/auth/logout');
		} finally {
			// Full reload drops all client state; the root layout then sends the visitor to login.
			window.location.assign(resolve('/'));
		}
	}
</script>

{#snippet badge(count: number | null | undefined, corner = false)}
	{#if count}
		<span
			data-testid="nav-badge"
			class="rounded-full bg-primary px-1.5 text-xs leading-5 font-semibold text-primary-foreground {corner
				? 'absolute -top-1 left-full -ml-2'
				: 'ml-auto'}"
		>
			<span aria-hidden="true">{count}</span>
			<span class="sr-only">{m.nav_duplicates_open({ count })}</span>
		</span>
	{/if}
{/snippet}

<div class="flex min-h-screen flex-col" style="--nav-h: {navHeight}px">
	<header
		class="sticky top-0 z-10 flex h-14 items-center justify-between border-b bg-background px-4"
	>
		<a
			href={resolve('/')}
			class="rounded-md text-lg font-semibold focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none"
		>
			{m.app_name()}
		</a>
		<DropdownMenu.Root>
			<DropdownMenu.Trigger>
				{#snippet child({ props })}
					<Button {...props} variant="ghost" aria-label="{user.display_name}, {m.user_menu()}">
						<CircleUserIcon aria-hidden="true" />
						<span class="max-w-40 truncate">{user.display_name}</span>
					</Button>
				{/snippet}
			</DropdownMenu.Trigger>
			<DropdownMenu.Content align="end" class="w-48">
				<DropdownMenu.Group>
					<DropdownMenu.GroupHeading>{m.theme_label()}</DropdownMenu.GroupHeading>
					<DropdownMenu.RadioGroup
						value={userPrefersMode.current}
						onValueChange={(value) => setMode(value as 'light' | 'dark' | 'system')}
					>
						{#each themes as theme (theme.value)}
							<DropdownMenu.RadioItem value={theme.value}>
								<theme.icon aria-hidden="true" />
								{theme.label()}
							</DropdownMenu.RadioItem>
						{/each}
					</DropdownMenu.RadioGroup>
				</DropdownMenu.Group>
				<DropdownMenu.Separator />
				<DropdownMenu.Item onSelect={logout}>
					<LogOutIcon aria-hidden="true" />
					{m.logout()}
				</DropdownMenu.Item>
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	</header>

	<div class="flex flex-1">
		<aside class="hidden w-56 shrink-0 border-r p-2 md:block">
			<nav aria-label={m.nav_main()} class="flex flex-col gap-1">
				{#each nav as item (item.href)}
					<a
						href={item.href}
						aria-current={isActive(item.route) ? 'page' : undefined}
						class="flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none aria-[current=page]:bg-accent aria-[current=page]:text-accent-foreground"
					>
						<item.icon class="size-4" aria-hidden="true" />
						{item.label()}
						{@render badge(item.badge?.())}
					</a>
				{/each}
			</nav>
		</aside>
		<main class="min-w-0 flex-1 pb-[var(--nav-h)] md:pb-0">
			{@render children()}
		</main>
	</div>

	<nav
		bind:clientHeight={navHeight}
		aria-label={m.nav_main()}
		class="fixed inset-x-0 bottom-0 z-10 flex border-t bg-background md:hidden"
	>
		{#each nav as item (item.href)}
			<a
				href={item.href}
				aria-current={isActive(item.route) ? 'page' : undefined}
				class="flex flex-auto flex-col items-center gap-1 px-1 py-2 text-center text-xs font-medium [overflow-wrap:anywhere] hyphens-auto hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none aria-[current=page]:bg-accent aria-[current=page]:text-accent-foreground"
			>
				<span class="relative">
					<item.icon class="size-5" aria-hidden="true" />
					{@render badge(item.badge?.(), true)}
				</span>
				{item.label()}
			</a>
		{/each}
	</nav>
</div>
