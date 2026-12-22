<script lang="ts">
	import type { Snippet } from 'svelte';
	import { resolve } from '$app/paths';
	import { page } from '$app/state';
	import CircleUserIcon from '@lucide/svelte/icons/circle-user';
	import EllipsisIcon from '@lucide/svelte/icons/ellipsis';
	import LogOutIcon from '@lucide/svelte/icons/log-out';
	import SettingsIcon from '@lucide/svelte/icons/settings';
	import ShieldIcon from '@lucide/svelte/icons/shield';
	import { api, type UserOut } from '#lib/api/client.js';
	import { Button } from '#lib/components/ui/button/index.js';
	import * as DropdownMenu from '#lib/components/ui/dropdown-menu/index.js';
	import { duplicates, refreshOpenCount } from '#lib/duplicates/count.svelte.js';
	import { navItems, type NavItem, type NavRoute } from '#lib/nav.js';
	import { m } from '#lib/paraglide/messages.js';
	import { refreshReviewCount, reviewCount } from '#lib/review/count.svelte.js';

	let { user, children }: { user: UserOut; children: Snippet } = $props();

	// the phone nav grows when a label wraps; what sits above it follows
	let navHeight = $state(64);

	const editor = $derived(user.role === 'admin' || user.role === 'editor');
	const nav = $derived(navItems(user.role));
	const phoneItems = $derived(nav.filter((item) => item.phone));
	const more = $derived(nav.filter((item) => !item.phone));
	// The photos to review and the pairs waiting for a decision change in the background: asked
	// again on every page change. The duplicates page knows its number itself.
	$effect(() => {
		if (!editor) return;
		void refreshReviewCount();
		if (!(page.route.id ?? '').startsWith('/duplicates')) void refreshOpenCount();
	});

	const count = (item: NavItem) =>
		item.badge === 'review'
			? reviewCount.open
			: item.badge === 'duplicates'
				? duplicates.open
				: null;
	const entry =
		'relative flex flex-auto flex-col items-center gap-1 px-1 py-2 text-center text-xs font-medium [overflow-wrap:anywhere] hyphens-auto hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none aria-[current=page]:bg-accent aria-[current=page]:text-accent-foreground';
	const testid = (item: NavItem) => (item.badge === 'review' ? 'nav-badge-review' : 'nav-badge');

	// The route id has no base path, so this holds under a sub-path too.
	function isActive(route: NavRoute) {
		const id = page.route.id ?? '';
		// the photo pages belong to Photos
		if (route === '/') return id === '/' || id.startsWith('/photos');
		return id.startsWith(route);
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

{#snippet badge(count: number | null | undefined, testid: string, corner = false)}
	{#if count}
		<span
			data-testid={testid}
			class="rounded-full bg-primary px-1.5 text-xs leading-5 font-semibold text-primary-foreground {corner
				? 'absolute top-1 left-1/2 ml-0.5'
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
				<DropdownMenu.Item>
					{#snippet child({ props })}
						<a {...props} href={resolve('/settings')}>
							<SettingsIcon aria-hidden="true" />
							{m.nav_settings()}
						</a>
					{/snippet}
				</DropdownMenu.Item>
				{#if user.role === 'admin'}
					<DropdownMenu.Item>
						{#snippet child({ props })}
							<a {...props} href={resolve('/admin')}>
								<ShieldIcon aria-hidden="true" />
								{m.nav_admin()}
							</a>
						{/snippet}
					</DropdownMenu.Item>
				{/if}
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
				{#each nav as item (item.route)}
					<a
						href={resolve(item.route)}
						aria-current={isActive(item.route) ? 'page' : undefined}
						class="flex items-center gap-2 rounded-md px-3 py-2 text-sm font-medium hover:bg-muted focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:outline-none aria-[current=page]:bg-accent aria-[current=page]:text-accent-foreground"
					>
						<item.icon class="size-4" aria-hidden="true" />
						{item.label()}
						{@render badge(count(item), testid(item))}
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
		{#each phoneItems as item (item.route)}
			<a
				href={resolve(item.route)}
				aria-current={isActive(item.route) ? 'page' : undefined}
				class={entry}
			>
				<item.icon class="size-5" aria-hidden="true" />
				{item.label()}
				{@render badge(count(item), testid(item), true)}
			</a>
		{/each}
		<DropdownMenu.Root>
			<DropdownMenu.Trigger>
				{#snippet child({ props })}
					<button
						{...props}
						aria-current={more.some((item) => isActive(item.route)) ? 'page' : undefined}
						class={entry}
					>
						<EllipsisIcon class="size-5" aria-hidden="true" />
						{m.nav_more()}
						{@render badge(duplicates.open, 'nav-badge', true)}
					</button>
				{/snippet}
			</DropdownMenu.Trigger>
			<DropdownMenu.Content side="top" align="end" class="w-48">
				{#each more as item (item.route)}
					<DropdownMenu.Item class="py-3">
						{#snippet child({ props })}
							<a
								{...props}
								href={resolve(item.route)}
								aria-current={isActive(item.route) ? 'page' : undefined}
							>
								<item.icon aria-hidden="true" />
								{item.label()}
								{#if item.badge === 'duplicates'}
									{@render badge(duplicates.open, 'nav-badge')}
								{/if}
							</a>
						{/snippet}
					</DropdownMenu.Item>
				{/each}
			</DropdownMenu.Content>
		</DropdownMenu.Root>
	</nav>
</div>
