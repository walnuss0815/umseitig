<script lang="ts" module>
	export type NavTab = {
		href: string;
		label: string;
		active: boolean;
		badge?: { count: number; text: string } | null;
		testid?: string;
	};
</script>

<script lang="ts">
	import { afterNavigate } from '$app/navigation';
	import { tick } from 'svelte';
	import * as Tabs from '#lib/components/ui/tabs/index.js';

	let { label, items }: { label: string; items: NavTab[] } = $props();

	const value = $derived(items.find((item) => item.active)?.href ?? '');

	// A navigation moves the focus to the page; one made from the tab list keeps it on the tabs, now
	// on the active one.
	let list = $state<HTMLElement | null>(null);
	let fromTabs = false;
	afterNavigate(() => {
		if (!fromTabs) return;
		fromTabs = false;
		void tick().then(() =>
			list?.querySelector<HTMLElement>('[role=tab][aria-selected=true]')?.focus()
		);
	});

	// The tabs are links: Enter and Space follow the link instead of only selecting the tab.
	function follow(event: KeyboardEvent) {
		if (event.key === 'Enter' || event.key === ' ') (event.currentTarget as HTMLElement).click();
	}
</script>

<Tabs.Root {value} activationMode="manual" class="px-4 pt-4">
	<Tabs.List
		variant="line"
		aria-label={label}
		bind:ref={list}
		onclickcapture={() => (fromTabs = true)}
		onkeydowncapture={(event: KeyboardEvent) => {
			if (event.key === 'Enter' || event.key === ' ') fromTabs = true;
		}}
		class="h-auto w-full max-w-full justify-start overflow-x-auto border-b p-0"
	>
		{#each items as item (item.href)}
			<Tabs.Trigger value={item.href} class="min-h-11 flex-none px-3">
				{#snippet child({ props })}
					<!-- eslint-disable svelte/no-navigation-without-resolve -- the callers resolve `href` -->
					<a
						{...props}
						href={item.href}
						data-testid={item.testid}
						onkeydown={(event) => {
							(props as { onkeydown?: (event: KeyboardEvent) => void }).onkeydown?.(event);
							follow(event);
						}}
					>
						{item.label}
						{#if item.badge}
							<span
								class="ml-2 rounded-full bg-primary px-1.5 text-xs leading-5 font-semibold text-primary-foreground"
							>
								<span aria-hidden="true">{item.badge.count}</span>
								<span class="sr-only">{item.badge.text}</span>
							</span>
						{/if}
					</a>
					<!-- eslint-enable svelte/no-navigation-without-resolve -->
				{/snippet}
			</Tabs.Trigger>
		{/each}
	</Tabs.List>
</Tabs.Root>
